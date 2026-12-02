"""Exact-duplicate handling shared by ``dedupe``, ``analyze``, ``propose``
and ``report``.

Duplicates are files with the same sha256 (identical bytes). Recovery runs
produce huge numbers of them (the same photo restored from several
clusters/snapshots), so one *canonical* record is chosen per group and the
rest are treated as redundant copies:

* ``analyze`` extracts evidence once per group and shares it (huge saving);
* ``propose`` names/sorts only the canonical file and either skips the rest
  (default) or quarantines them in a ``_duplicates`` folder;
* ``namerescue dedupe`` reports the groups and reclaimable space and writes
  a reviewable ``duplicates.csv`` -- it never moves or deletes anything.

Nothing in NameRescue deletes files: quarantine is a move/copy that
``undo`` reverses.
"""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from pathlib import Path

from . import inventory, types
from .inventory import Record

DEFAULT_FOLDER = "_duplicates"

# File names that carry no information: long hex digests (SHA-1/MD5 names
# produced by some recovery tools), and generic recovery counters.
_RANDOM_NAME_RE = re.compile(
    r"^(?:[0-9a-f]{16,}|f\d{4,}|file\d{3,}|recovery\d{3,}|\d{6,})$", re.IGNORECASE
)


_COPY_MARKS_RE = re.compile(r"(?:\([^()]+\))+$")


def copy_marks(src: str) -> int:
    """Number of trailing ``(...)`` groups in the file stem -- the "(2)",
    "(3)(2)" suffixes that copy/restore tools append to duplicates. A copy
    with fewer of them is closer to the original name."""
    m = _COPY_MARKS_RE.search(Path(src).stem)
    return len(re.findall(r"\([^()]+\)", m.group(0))) if m else 0


def looks_random_name(src: str) -> bool:
    """True when the file's own name looks machine-generated (so a copy with
    a human name should win as canonical)."""
    return bool(_RANDOM_NAME_RE.match(Path(src).stem))


def _best_conf(rec: Record) -> float:
    return max((float(c.get("confidence", 0.0)) for c in rec.candidates), default=0.0)


def canonical_key(rec: Record) -> tuple:
    """Sort key: smaller is better. Order of preference:

    1. a record that was already applied (its content is already filed),
    2. a typed file over an unknown one, 3. an intact over a damaged one,
    4. the one with the most confident name evidence, 5. the fewest
    trailing "(n)" copy markers in its filename, 6. one whose own filename
    is meaningful, 7. a stable tie-break on path.
    """
    return (
        0 if rec.status == inventory.STATUS_APPLIED else 1,
        1 if rec.type == types.UNKNOWN else 0,
        1 if rec.damaged else 0,
        -_best_conf(rec),
        copy_marks(rec.src),
        1 if looks_random_name(rec.src) else 0,
        rec.src.lower(),
    )


def pick_canonical(group: list[Record]) -> Record:
    return min(group, key=canonical_key)


def group_by_hash(records: list[Record]) -> dict[str, list[Record]]:
    """Map sha256 -> records, for hashes shared by two or more records."""
    groups: dict[str, list[Record]] = defaultdict(list)
    for rec in records:
        if rec.sha256:
            groups[rec.sha256].append(rec)
    return {h: g for h, g in groups.items() if len(g) > 1}


def run(work_dir: str, *, out: str | None = None) -> dict[str, int]:
    """Report duplicate groups; write ``duplicates.csv``. Read-only on the
    inventory and on the files. Returns summary counts."""
    inv_path = Path(work_dir) / "inventory.jsonl"
    out_path = Path(out) if out else Path(work_dir) / "duplicates.csv"
    records = inventory.read_records(inv_path)
    groups = group_by_hash(records)

    redundant = 0
    reclaimable = 0
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["group", "role", "id", "src", "size", "type", "canonical_src"])
        # Biggest wasted space first, so the review starts with what matters.
        ordered = sorted(
            groups.items(),
            key=lambda kv: (-(len(kv[1]) - 1) * kv[1][0].size, kv[0]),
        )
        for sha, group in ordered:
            keep = pick_canonical(group)
            w.writerow([sha[:12], "keep", keep.id, keep.src, keep.size, keep.type, keep.src])
            for rec in sorted(group, key=lambda r: r.src.lower()):
                if rec is keep:
                    continue
                w.writerow([sha[:12], "duplicate", rec.id, rec.src, rec.size, rec.type, keep.src])
                redundant += 1
                reclaimable += rec.size
    return {
        "records": len(records),
        "groups": len(groups),
        "redundant": redundant,
        "reclaimable_bytes": reclaimable,
    }
