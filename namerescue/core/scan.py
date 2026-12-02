"""``scan`` stage: walk a source tree, hash every file, seed the inventory.

Read-only. Streams files in 1 MB chunks for sha256. Merges into an existing
inventory (files already present by ``src`` path are left untouched), so a
re-run picks up newly restored files without redoing work.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime
from pathlib import Path

from . import inventory
from .inventory import Record
from .log import Progress

_CHUNK = 1024 * 1024
_log = logging.getLogger("namerescue")


def hash_file(path: Path) -> tuple[str, int]:
    """Return (sha256_hex, size_bytes), streaming to bound memory."""
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(_CHUNK)
            if not chunk:
                break
            size += len(chunk)
            h.update(chunk)
    return h.hexdigest(), size


def run(
    src_dir: str,
    work_dir: str,
    *,
    min_size: int = 0,
    include_ext: list[str] | None = None,
    limit: int | None = None,
) -> int:
    """Scan ``src_dir`` into ``<work_dir>/inventory.jsonl``.

    Returns the number of newly added records.
    """
    src = Path(src_dir)
    inv_path = Path(work_dir) / "inventory.jsonl"
    existing = inventory.read_records(inv_path)
    known_src = {r.src for r in existing}

    inc = None
    if include_ext:
        inc = {e.lower().lstrip(".") for e in include_ext}

    index_progress = Progress(None, "scan:index", every=200, unit="indexed")
    candidates: list[Path] = []
    for p in src.rglob("*"):
        if not p.is_file():
            continue
        index_progress.tick()
        if inc is not None and p.suffix.lower().lstrip(".") not in inc:
            continue
        if p.as_posix() in known_src:
            continue
        candidates.append(p)
        if limit is not None and len(candidates) >= limit:
            break
    index_progress.done()

    progress = Progress(len(candidates), "scan:hash")
    added: list[Record] = []
    for p in candidates:
        try:
            stat = p.stat()
            if stat.st_size < min_size:
                progress.tick()
                continue
            digest, size = hash_file(p)
            mtime = datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")
        except (OSError, OverflowError, ValueError) as exc:
            _log.warning(
                "scan skipped file %s: %s",
                p.as_posix(),
                exc,
                extra={"stage": "scan"},
            )
            progress.tick()
            continue
        else:
            added.append(
                Record(
                    id=digest[:8],
                    src=p.as_posix(),
                    size=size,
                    mtime=mtime,
                    sha256=digest,
                    status=inventory.STATUS_SCANNED,
                    src_root=src.as_posix(),
                )
            )
        progress.tick()
    progress.done()

    inventory.write_records(inv_path, existing + added)
    return len(added)
