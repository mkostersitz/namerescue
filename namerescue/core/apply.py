"""``apply`` and ``undo``: transactional, journaled, reversible renames.

Safety model:
- The plan (plan.csv) is user-editable; edited proposals are re-sanitized
  on load, and rows with ``action=skip`` are ignored.
- Every operation is written to ``journal.jsonl`` (append + fsync) BEFORE it
  happens, so a crash mid-apply is recoverable: re-running ``apply`` verifies
  filesystem state and only performs work not yet done.
- Nothing is ever overwritten. Destination collisions are resolved with a
  numeric suffix; ``undo`` refuses to move a file back onto an occupied path.
- ``--mode rename`` moves files; ``--mode copy`` copies to ``--dest``
  leaving originals untouched (safest for first runs).
- If plan.csv has a ``dest_dir`` column (written by ``propose``: a type
  folder plus the original sub-path), files go to ``<base>/<dest_dir>/``
  where ``<base>`` is ``--dest`` (copy) or the row's scan ``root`` (rename).
  ``dest_dir`` is re-sanitized and can never escape the base. Plans without
  the column behave as before (rename in place / flat copy).
"""

from __future__ import annotations

import csv
import json
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from . import inventory
from .sanitize import sanitize_rel_dir, sanitize_stem

_log = logging.getLogger("namerescue")


def _split_name(filename: str) -> tuple[str, str]:
    """Split into (stem, ext) keeping a leading-dot-free extension."""
    p = Path(filename)
    return p.stem, p.suffix


def _sanitize_filename(filename: str, dir_len: int) -> str:
    stem, ext = _split_name(filename)
    safe_stem = sanitize_stem(stem, dir_len=dir_len, ext_len=len(ext))
    return f"{safe_stem}{ext}"


def _jkey(entry: dict[str, Any], base: str | None = None) -> str:
    """Journal identity of one operation: record id + source path + the
    destination base folder.

    * Record ids are only the first 8 hex digits of the content hash, so
      identical files (duplicates) and rare hash-prefix collisions share an
      id: the source path is part of the key.
    * The base is part of the key so that copying the same plan to a *new*
      ``--dest`` is a new operation instead of being mistaken for the
      already-completed copy into the old one. Journal lines written before
      ``base`` was recorded fall back to the destination's parent folder.
    """
    if base is None:
        base = entry.get("base") or Path(entry.get("dest", "")).parent.as_posix()
    return f"{entry['id']}|{Path(entry['src']).as_posix()}|{os.path.normcase(base)}"


def _read_journal(path: Path) -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return entries
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                obj = json.loads(line)
                entries[_jkey(obj)] = obj
    return entries


def _append_journal(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def _op_done(op: str, src: Path, dest: Path) -> bool:
    if op == "rename":
        return dest.exists() and not src.exists()
    return dest.exists()  # copy


def _unique_dest(target_dir: Path, filename: str, used: set[str]) -> Path:
    stem, ext = _split_name(filename)
    cand = filename
    i = 2
    while cand.lower() in used or (target_dir / cand).exists():
        cand = f"{stem} ({i}){ext}"
        i += 1
    used.add(cand.lower())
    return target_dir / cand


def _load_plan(plan_path: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    with plan_path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            rows.append(row)
    return rows


def run(
    plan_path: str,
    *,
    mode: str = "rename",
    dest: str | None = None,
    yes: bool = False,
) -> dict[str, int]:
    """Execute a plan. Returns summary counts."""
    plan = Path(plan_path)
    if mode == "copy" and not dest:
        raise ValueError("--mode copy requires --dest")

    rows = [r for r in _load_plan(plan) if r.get("action", "").strip().lower() != "skip"]
    rows = [r for r in rows if r.get("proposed", "").strip()]

    journal_path = plan.parent / "journal.jsonl"
    journal = _read_journal(journal_path)

    if not yes:
        print(f"About to {mode} {len(rows)} file(s).")
        if mode == "copy":
            print(f"  destination: {dest}")
        reply = input("Proceed? [y/N] ").strip().lower()
        if reply not in ("y", "yes"):
            print("Aborted.")
            return {"applied": 0, "skipped": 0, "errors": 0, "already": 0}

    dest_root = Path(dest) if dest else None
    if dest_root is not None:
        dest_root.mkdir(parents=True, exist_ok=True)

    used_by_dir: dict[str, set[str]] = {}
    counts = {"applied": 0, "skipped": 0, "errors": 0, "already": 0}
    done: set[tuple[str, str]] = set()

    for row in rows:
        rid = row["id"]
        src = Path(row["src"])
        rel_dir = sanitize_rel_dir(row.get("dest_dir") or "")
        if dest_root is not None:
            base_dir = dest_root
        else:
            root = (row.get("root") or "").strip()
            # Rename mode needs a known root to place files below; without
            # one (old plans) keep the file where it is.
            base_dir = Path(root) if root and rel_dir else src.parent
            if not (root and rel_dir):
                rel_dir = ""
        target_dir = base_dir / rel_dir if rel_dir else base_dir
        used = used_by_dir.setdefault(target_dir.as_posix(), set())

        key = _jkey({"id": rid, "src": src.as_posix()}, base_dir.as_posix())
        prior = journal.get(key)
        if prior is not None:
            src_p, dest_p = Path(prior["src"]), Path(prior["dest"])
            if _op_done(prior["op"], src_p, dest_p):
                counts["already"] += 1
                done.add((rid, src.as_posix()))
                continue
            # Journaled but not completed (crash between write-ahead and op):
            # retry the exact same operation idempotently, no re-journal.
            dest_p = Path(prior["dest"])
        else:
            safe = _sanitize_filename(row["proposed"], len(target_dir.as_posix()) + 1)
            dest_p = _unique_dest(target_dir, safe, used)

        if not src.exists():
            _log.warning("source missing, skipping",
                         extra={"record_id": rid, "stage": "apply"})
            counts["skipped"] += 1
            continue

        op = "copy" if mode == "copy" else "rename"
        if prior is None:
            _append_journal(
                journal_path,
                {"id": rid, "src": src.as_posix(), "dest": dest_p.as_posix(),
                 "op": op, "base": base_dir.as_posix(),
                 "ts": datetime.now().isoformat(timespec="seconds")},
            )
        try:
            dest_p.parent.mkdir(parents=True, exist_ok=True)
            if op == "copy":
                shutil.copy2(src, dest_p)
            else:
                os.rename(src, dest_p)
            counts["applied"] += 1
            done.add((rid, src.as_posix()))
        except OSError as exc:
            _log.error("apply failed: %s", exc,
                       extra={"record_id": rid, "stage": "apply"})
            counts["errors"] += 1

    if mode != "copy":
        # Only a move changes where the file lives (and so makes the
        # inventory's ``src`` stale). A copy leaves the source in place, so
        # the record stays eligible for the next run / another destination.
        _update_inventory_status(plan.parent, done)
    return counts


def _prune_empty_dirs(start: Path, base: Path | None) -> None:
    """Remove now-empty directories from ``start`` upward, never touching
    ``base`` itself or anything outside it. ``rmdir`` only succeeds on empty
    directories, so nothing with content can be lost."""
    if base is None:
        return
    cur = start
    while cur != base and base in cur.parents:
        try:
            cur.rmdir()
        except OSError:
            return
        cur = cur.parent


def _update_inventory_status(work_dir: Path, done: set[tuple[str, str]]) -> None:
    """Best-effort: mark moved records as applied in the inventory."""
    inv_path = work_dir / "inventory.jsonl"
    if not inv_path.exists():
        return
    records = inventory.read_records(inv_path)
    changed = False
    for rec in records:
        if rec.status == inventory.STATUS_PROPOSED and (rec.id, Path(rec.src).as_posix()) in done:
            rec.status = inventory.STATUS_APPLIED
            changed = True
    if changed:
        inventory.write_records(inv_path, records)


def _entry_base(entry: dict[str, Any]) -> Path | None:
    base = entry.get("base")
    return Path(base) if base else None


def undo(journal_path: str, *, yes: bool = False) -> dict[str, int]:
    """Reverse a journal: move renames back, remove copies. Never overwrites."""
    jpath = Path(journal_path)
    entries = list(_read_journal(jpath).values())
    if not entries:
        print("Nothing to undo.")
        return {"undone": 0, "skipped": 0, "errors": 0}

    if not yes:
        reply = input(f"Undo {len(entries)} operation(s)? [y/N] ").strip().lower()
        if reply not in ("y", "yes"):
            print("Aborted.")
            return {"undone": 0, "skipped": 0, "errors": 0}

    counts = {"undone": 0, "skipped": 0, "errors": 0}
    # Reverse order so later collisions unwind before earlier ones.
    for entry in reversed(entries):
        src, dest = Path(entry["src"]), Path(entry["dest"])
        op = entry["op"]
        try:
            if op == "rename":
                if not dest.exists():
                    counts["skipped"] += 1
                    continue
                if src.exists():
                    _log.warning("undo target occupied, skipping",
                                 extra={"record_id": entry["id"], "stage": "undo"})
                    counts["skipped"] += 1
                    continue
                src.parent.mkdir(parents=True, exist_ok=True)
                os.rename(dest, src)
                counts["undone"] += 1
                _prune_empty_dirs(dest.parent, _entry_base(entry))
            else:  # copy: remove the copied file, original untouched
                if dest.exists():
                    dest.unlink()
                    counts["undone"] += 1
                    _prune_empty_dirs(dest.parent, _entry_base(entry))
                else:
                    counts["skipped"] += 1
        except OSError as exc:
            _log.error("undo failed: %s", exc,
                       extra={"record_id": entry["id"], "stage": "undo"})
            counts["errors"] += 1

    if counts["errors"] == 0 and counts["undone"] > 0:
        # Journal fully reversed; retire it so a re-run is a clean no-op.
        jpath.rename(jpath.with_suffix(".jsonl.undone"))
    return counts
