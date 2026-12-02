"""The inventory: one JSONL record per source file.

Stages read the whole inventory, process records that still need work
(gated by ``status``), and atomically rewrite the file. This is simple and
robust; ``propose`` on 100k records stays well under the 60 s target.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# Pipeline order; a stage processes records at or before its prerequisite
# status and advances them. See SPEC 4.2.
STATUS_SCANNED = "scanned"
STATUS_IDENTIFIED = "identified"
STATUS_ANALYZED = "analyzed"
STATUS_PROPOSED = "proposed"
STATUS_APPLIED = "applied"
STATUS_SKIPPED = "skipped"
STATUS_ERROR = "error"


@dataclass
class Record:
    """One source file's evolving state across the pipeline."""

    id: str
    src: str
    size: int
    mtime: str
    sha256: str
    type: str = "unknown"
    mime: str = ""
    ext: str = ""
    id_confidence: float = 0.0
    evidence: dict[str, Any] = field(default_factory=dict)
    candidates: list[dict[str, Any]] = field(default_factory=list)
    damaged: bool = False
    error: str | None = None
    proposed: str | None = None
    duplicate_of: str | None = None
    status: str = STATUS_SCANNED
    # Why a file could not be typed, e.g. "unknown:random" (see identify).
    # Empty for identified files. Older inventories simply lack this field.
    group: str = ""
    # Directory that was scanned to find this file (``scan`` records it) and
    # the destination sub-folder chosen by ``propose`` (relative, POSIX).
    # Older inventories lack both; consumers fall back gracefully.
    src_root: str = ""
    dest_dir: str = ""

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Record":
        known = {f: d.get(f) for f in cls.__dataclass_fields__ if f in d}
        return cls(**known)  # type: ignore[arg-type]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def read_records(path: str | Path) -> list[Record]:
    """Load every record from a JSONL inventory (missing file -> empty)."""
    p = Path(path)
    if not p.exists():
        return []
    records: list[Record] = []
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            records.append(Record.from_dict(json.loads(line)))
    return records


def write_records(path: str | Path, records: Iterable[Record]) -> None:
    """Atomically rewrite the inventory (temp file + os.replace)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".inv-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            for rec in records:
                fh.write(json.dumps(rec.to_dict(), ensure_ascii=False))
                fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def iter_records(path: str | Path) -> Iterator[Record]:
    """Stream records without holding the whole inventory in memory."""
    p = Path(path)
    if not p.exists():
        return
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield Record.from_dict(json.loads(line))
