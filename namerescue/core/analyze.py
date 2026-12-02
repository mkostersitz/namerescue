"""``analyze`` stage: run the type-appropriate extractor on each file.

Each extractor call is wrapped in a catch-all and a wall-clock timeout, so
a hanging or crashing plugin degrades one record to an error rather than
aborting the run. Extractors are contractually forbidden from raising, but
the core guards anyway.
"""

from __future__ import annotations

import copy
import logging
import threading
from pathlib import Path
from typing import Any, Callable

from . import dedupe, inventory
from .config import load_config
from .inventory import Record
from .log import Progress
from .plugin import Evidence
from .registry import load_extractors

_log = logging.getLogger("namerescue")


def _call_with_timeout(fn: Callable[[], Any], timeout: float) -> tuple[Any, BaseException | None]:
    """Run ``fn`` in a daemon thread; abandon it if it exceeds ``timeout``.

    A truly hung extractor leaves a daemon thread that dies with the
    process; acceptable for a batch tool and avoids blocking the whole run.
    """
    box: dict[str, Any] = {}

    def target() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - capture everything
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        return None, TimeoutError(f"extract exceeded {timeout:.0f}s")
    if "error" in box:
        return None, box["error"]
    return box.get("value"), None


def _apply_evidence(rec: Record, evidence: Evidence) -> None:
    rec.evidence = dict(evidence.fields)
    rec.candidates = [
        {"name": c.name, "confidence": round(float(c.confidence), 3), "source": c.source}
        for c in evidence.candidates
    ]
    rec.damaged = bool(evidence.damaged)
    rec.error = None
    rec.status = inventory.STATUS_ANALYZED


def run(
    work_dir: str,
    *,
    only_types: set[str] | None = None,
    force: bool = False,
    limit: int | None = None,
    timeout: float = 30.0,
) -> tuple[int, int]:
    """Analyze identified records. Returns (analyzed_count, error_count)."""
    inv_path = Path(work_dir) / "inventory.jsonl"
    records = inventory.read_records(inv_path)
    extractors = load_extractors()

    def needs_work(r: Record) -> bool:
        if only_types is not None and r.type not in only_types:
            return False
        if force:
            return r.status in (inventory.STATUS_IDENTIFIED, inventory.STATUS_ANALYZED,
                                inventory.STATUS_ERROR)
        return r.status == inventory.STATUS_IDENTIFIED

    todo = [r for r in records if needs_work(r)]
    if limit is not None:
        todo = todo[:limit]

    # Identical bytes give identical evidence, so extract once per sha256
    # group and copy the result to the other members afterwards.
    total = len(todo)
    followers: dict[str, list[Record]] = {}
    if load_config(work_dir).get("dedupe", {}).get("analyze_once", True):
        by_hash: dict[str, list[Record]] = {}
        for r in todo:
            by_hash.setdefault(r.sha256, []).append(r)
        reps = {h: dedupe.pick_canonical(g) for h, g in by_hash.items()}
        followers = {
            h: [r for r in g if r is not reps[h]] for h, g in by_hash.items() if len(g) > 1
        }
        todo = [r for r in todo if reps[r.sha256] is r]

    progress = Progress(total, "analyze")
    analyzed = errors = 0
    for rec in todo:
        extractor = extractors.get(rec.type)
        if extractor is None:
            # No extractor for this type: nothing to analyze, but it is not
            # an error. Leave evidence empty and advance so propose can floor-name it.
            rec.candidates = []
            rec.evidence = {}
            rec.status = inventory.STATUS_ANALYZED
            analyzed += 1
            progress.tick()
            continue

        value, err = _call_with_timeout(
            lambda e=extractor, r=rec: e.extract(r.src, r.size), timeout
        )
        if err is not None or not isinstance(value, Evidence):
            rec.error = str(err) if err is not None else "extractor returned non-Evidence"
            rec.candidates = []
            rec.status = inventory.STATUS_ERROR
            _log.warning(
                "extract failed", extra={"record_id": rec.id, "type": rec.type, "stage": "analyze"}
            )
            errors += 1
        else:
            _apply_evidence(rec, value)
            analyzed += 1
        progress.tick()

    for rec in todo:
        for dup in followers.get(rec.sha256, []):
            dup.evidence = dict(rec.evidence)
            dup.candidates = copy.deepcopy(rec.candidates)
            dup.damaged = rec.damaged
            dup.error = rec.error
            dup.status = rec.status
            if rec.status == inventory.STATUS_ERROR:
                errors += 1
            else:
                analyzed += 1
            progress.tick()
    progress.done()

    inventory.write_records(inv_path, records)
    return analyzed, errors
