"""Shared ISO-BMFF / QuickTime helpers.

Recovered MOV/MP4 files frequently lose their first clusters while the
``moov`` atom (which iPhones write at the END of the file, after ``mdat``)
survives. A sequential box walk from byte 0 is useless on such a file, so
this module locates ``moov`` by *signature* instead:

    [size:4] 'moov' [child size:4] 'mvhd'

``mvhd`` is always the first child of ``moov`` and is exactly 108 (v0) or
120 (v1) bytes, so this 12-byte pattern is effectively impossible to hit by
chance in random data. Used by ``identify`` (to type such files) and by the
video extractor (to read their metadata).

Read cap: at most ``HEAD_CAP`` + ``TAIL_CAP`` (8 MiB each) per file.
"""

from __future__ import annotations

HEAD_CAP = 8 * 1024 * 1024
TAIL_CAP = 8 * 1024 * 1024

_MVHD_SIZES = (108, 120)
_MIN_MOOV = 8 + 108


def find_moov(blob: bytes) -> bytes | None:
    """Return the payload of the first *plausible* ``moov`` box in ``blob``.

    "Plausible" means the signature above matches and the declared box size
    can contain an ``mvhd``. The payload is clipped to the window if the box
    overruns it (a truncated ``moov`` still yields its leading children).
    Returns ``None`` when nothing qualifies. Never raises.
    """
    n = len(blob)
    start = 0
    while True:
        j = blob.find(b"moov", start)
        if j == -1:
            return None
        start = j + 1
        if j < 4 or j + 12 > n:
            continue
        if blob[j + 8 : j + 12] != b"mvhd":
            continue
        child = int.from_bytes(blob[j + 4 : j + 8], "big")
        if child not in _MVHD_SIZES:
            continue
        size = int.from_bytes(blob[j - 4 : j], "big")
        if size != 0 and size < _MIN_MOOV:
            continue
        end = n if size == 0 else min(j - 4 + size, n)
        return blob[j + 4 : end]


def handler_types(moov_payload: bytes, limit: int = 32) -> list[str]:
    """Return the media-handler subtypes (``vide``, ``soun``, ``mdta`` ...)
    found in ``hdlr`` atoms of a ``moov`` payload, in file order."""
    out: list[str] = []
    n = len(moov_payload)
    pos = 0
    while len(out) < limit:
        i = moov_payload.find(b"hdlr", pos)
        if i == -1:
            break
        pos = i + 4
        # 'hdlr' + version/flags(4) + pre_defined(4) + handler_type(4)
        if i + 16 > n:
            break
        raw = moov_payload[i + 12 : i + 16]
        if all(32 <= b < 127 for b in raw):
            out.append(raw.decode("ascii"))
    return out


def classify_moov(moov_payload: bytes) -> tuple[str, float]:
    """Map a ``moov`` payload to ``(canonical_type, confidence)``.

    Confidence is deliberately modest: the file *head* is gone, so we know
    the metadata is real but cannot vouch for the whole file.
    """
    kinds = handler_types(moov_payload)
    apple = b"com.apple." in moov_payload
    if "vide" in kinds:
        return ("mov" if apple else "mp4"), 0.6
    if "soun" in kinds:
        return "m4a", 0.55
    return ("mov" if apple else "mp4"), 0.5


def find_moov_in_file(path: str, size: int) -> bytes | None:
    """Look for a ``moov`` atom in the head and tail windows of a file."""
    try:
        with open(path, "rb") as fh:  # noqa: PTH123
            head = fh.read(HEAD_CAP)
            tail = b""
            if size > HEAD_CAP and size > len(head):
                fh.seek(max(HEAD_CAP, size - TAIL_CAP))
                tail = fh.read(TAIL_CAP)
    except OSError:
        return None
    return find_moov(head) or (find_moov(tail) if tail else None)
