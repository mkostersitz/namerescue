"""``identify`` stage: determine each file's true type from content.

Strategy: robust in-house signature detection first (dependency-light and
tolerant of leading garbage and truncation, both common in recovered
files), with ``puremagic`` as a secondary hint. Structure probes
disambiguate container formats (ZIP -> OOXML subtype, OLE -> legacy Office
subtype, RIFF/ftyp/EBML families).

Detection never reads more than a bounded header/tail window.
"""

from __future__ import annotations

import math
import zipfile
from pathlib import Path

from . import inventory, isobmff, types
from .log import Progress

_HEAD = 8192  # bytes read from the front for signature + structure probes
_SCAN = 65536  # wider window for OLE stream-name / OOXML member scans


def _read_head(path: Path, n: int) -> bytes:
    try:
        with path.open("rb") as fh:
            return fh.read(n)
    except OSError:
        return b""


def _utf16le(s: str) -> bytes:
    return s.encode("utf-16-le")


def _probe_zip(path: Path, head: bytes) -> tuple[str, float]:
    """A ZIP is likely OOXML; inspect member names to pick the subtype."""
    # Fast path: intact central directory.
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
    except (zipfile.BadZipFile, OSError):
        names = set()

    if names:
        if "word/document.xml" in names:
            return "docx", 0.99
        if "xl/workbook.xml" in names:
            return "xlsx", 0.99
        if "ppt/presentation.xml" in names:
            return "pptx", 0.99
        return "zip", 0.95

    # Salvage: central directory damaged (truncated tail). Scan raw bytes of
    # local file headers for the tell-tale OOXML part paths.
    blob = _read_head(path, _SCAN)
    if b"word/document.xml" in blob:
        return "docx", 0.75
    if b"xl/workbook.xml" in blob:
        return "xlsx", 0.75
    if b"ppt/presentation.xml" in blob:
        return "pptx", 0.75
    return "zip", 0.6


def _probe_ole(path: Path) -> tuple[str, float]:
    """Distinguish legacy Office / Outlook msg by scanning for the UTF-16LE
    stream names present in the OLE directory."""
    blob = _read_head(path, _SCAN)
    if _utf16le("WordDocument") in blob:
        return "doc", 0.95
    if _utf16le("Workbook") in blob or _utf16le("Book") in blob:
        return "xls", 0.95
    if _utf16le("PowerPoint Document") in blob:
        return "ppt", 0.95
    # Outlook .msg property streams (e.g. subject 0037001F).
    if _utf16le("__substg1.0_") in blob or _utf16le("__properties_version1.0") in blob:
        return "msg", 0.9
    return "doc", 0.5  # OLE of unknown subtype; guess doc, low confidence


def _probe_ftyp(head: bytes) -> tuple[str, float]:
    """ISO-BMFF: read the ftyp major brand + compatible brands."""
    # head[4:8] == b"ftyp"; box size at head[0:4].
    try:
        major = head[8:12].decode("latin-1").strip()
    except Exception:  # noqa: BLE001 - defensive on garbage
        major = ""
    brands = head[8:32].decode("latin-1", "replace")
    b = (major + " " + brands).lower()
    if "heic" in b or "heif" in b or "mif1" in b or "heix" in b:
        return "heic", 0.9
    if "qt" in b or major.lower() == "qt":
        return "mov", 0.9
    if "m4a" in b or "mp42" in brands.lower() and "m4a" in b:
        return "m4a", 0.85
    if "m4a" in b:
        return "m4a", 0.85
    if "isom" in b or "mp4" in b or "avc1" in b or "dash" in b or "mp42" in b:
        return "mp4", 0.9
    return "mp4", 0.6


def _probe_riff(head: bytes) -> tuple[str, float]:
    form = head[8:12]
    if form == b"AVI ":
        return "avi", 0.95
    if form == b"WAVE":
        return "wav", 0.95
    if form == b"WEBP":
        return "webp", 0.95
    return types.UNKNOWN, 0.0


_ASCII_TEXT = frozenset({9, 10, 13, *range(32, 127)})


def _looks_text(head: bytes) -> bool:
    """Heuristic: does this look like a text file (any encoding)?

    High-bit bytes only count as text when they form *valid UTF-8*; arbitrary
    binary (whose bytes are ~evenly distributed) fails both the UTF-8 decode
    and the printable-ASCII ratio, so recovered binary junk stays ``unknown``.
    """
    if not head:
        return False
    if head.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
        return True
    sample = head[:4096]
    # A NUL byte in the window is a strong binary signal (UTF-16 handled above).
    if b"\x00" in sample:
        return False
    # Prefer a strict UTF-8 read: real UTF-8 text decodes cleanly and is mostly
    # printable; random binary raises UnicodeDecodeError almost immediately.
    try:
        text = sample.decode("utf-8")
    except UnicodeDecodeError:
        # Fall back to a printable-ASCII ratio (catches latin-1/cp1252 text).
        printable = sum(1 for c in sample if c in _ASCII_TEXT)
        return printable / len(sample) > 0.85
    printable = sum(1 for ch in text if ch in "\t\n\r" or ch.isprintable())
    return printable / len(text) > 0.85


def _sniff_text_subtype(head: bytes) -> tuple[str, float]:
    # Decode a small window best-effort.
    try:
        text = head[:4096].decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        text = head[:4096].decode("latin-1", "replace")
    stripped = text.lstrip("﻿ \t\r\n")
    low = stripped[:512].lower()
    if low.startswith("<?xml"):
        # Could be xml or xhtml/html; treat generic xml unless html root seen.
        if "<html" in low or "<!doctype html" in low:
            return "html", 0.85
        return "xml", 0.85
    if low.startswith("<!doctype html") or low.startswith("<html") or "<html" in low[:200]:
        return "html", 0.8
    if stripped[:1] in "{[":
        return "json", 0.6  # confirmed weakly; extractor validates
    # csv: consistent delimiter across the first few lines
    lines = [ln for ln in stripped.splitlines() if ln.strip()][:5]
    if len(lines) >= 2:
        for delim in (",", ";", "\t", "|"):
            counts = [ln.count(delim) for ln in lines]
            if counts[0] >= 1 and len(set(counts)) == 1:
                return "csv", 0.55
    if stripped.startswith("#") or "\n#" in stripped[:200]:
        return "md", 0.5
    return "txt", 0.5


def detect(path: Path) -> tuple[str, float]:
    """Return (canonical_type, confidence) for one file."""
    head = _read_head(path, _HEAD)
    if not head:
        return types.UNKNOWN, 0.0

    # PDF: %PDF may sit up to ~1 KB into the file (recovery prepends garbage).
    idx = head[:1024].find(b"%PDF-")
    if idx != -1:
        return "pdf", 0.95 if idx == 0 else 0.8

    # ZIP family (OOXML lives here).
    if head[:2] == b"PK" and head[2:4] in (b"\x03\x04", b"\x05\x06", b"\x07\x08"):
        return _probe_zip(path, head)

    # OLE compound file (legacy Office, msg).
    if head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return _probe_ole(path)

    # 7z / rar archives.
    if head[:6] == b"7z\xbc\xaf\x27\x1c":
        return "7z", 0.98
    if head[:7] == b"Rar!\x1a\x07\x00" or head[:8] == b"Rar!\x1a\x07\x01\x00":
        return "rar", 0.98

    # Images with unambiguous signatures.
    if head[:3] == b"\xff\xd8\xff":
        return "jpg", 0.98
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", 0.99
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", 0.99
    if head[:2] in (b"II", b"MM") and head[2:4] in (b"\x2a\x00", b"\x00\x2a"):
        return "tiff", 0.9
    if head[:2] == b"BM":
        return "bmp", 0.85

    # RIFF family (avi/wav/webp).
    if head[:4] == b"RIFF":
        t, conf = _probe_riff(head)
        if t != types.UNKNOWN:
            return t, conf

    # ISO-BMFF (mp4/mov/m4a/heic).
    if head[4:8] == b"ftyp":
        return _probe_ftyp(head)

    # Matroska / WebM.
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "mkv", 0.95

    # ASF (wmv/wma) GUID.
    if head[:16] == b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9\x00\xaa\x00\x62\xce\x6c":
        # Distinguish audio vs video is hard from the header alone; default
        # to wmv (video) — the audio extractor also claims wma via analyze.
        return "wmv", 0.7

    # FLAC / OGG.
    if head[:4] == b"fLaC":
        return "flac", 0.98
    if head[:4] == b"OggS":
        return "ogg", 0.95

    # MP3: ID3v2 header or MPEG audio frame sync.
    if head[:3] == b"ID3":
        return "mp3", 0.95
    if head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xfa"):
        return "mp3", 0.85

    # RTF.
    if head[:5] == b"{\\rtf":
        return "rtf", 0.97

    # Email (eml): RFC 5322 header lines near the top.
    low_head = head[:512].lower()
    if (b"from:" in low_head and b"\nsubject:" in low_head) or low_head.startswith(
        (b"received:", b"return-path:", b"message-id:", b"delivered-to:")
    ):
        return "eml", 0.75

    # Text family fallback.
    if _looks_text(head):
        return _sniff_text_subtype(head)

    # Last resort for QuickTime/MP4: the first clusters were lost but the
    # ``moov`` atom (iPhones write it at the END of the file) survived.
    # Matched by a strict 12-byte signature, so random data can't trigger it.
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    moov = isobmff.find_moov_in_file(str(path), size) if size >= 128 else None
    if moov is not None:
        return isobmff.classify_moov(moov)

    return types.UNKNOWN, 0.0


# Groups assigned to files whose type could not be determined. They let the
# proposer/report treat "this is noise" differently from "format we don't
# know", and never imply a file type.
GROUP_EMPTY = "unknown:empty"
GROUP_ZERO = "unknown:zero-filled"
GROUP_RANDOM = "unknown:random"
GROUP_OTHER = "unknown:unrecognized"

_RANDOM_ENTROPY = 7.9  # bits/byte; real random data scores ~7.98 on 8 KiB


def _entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = [0] * 256
    for b in data:
        counts[b] += 1
    n = len(data)
    return -sum((c / n) * math.log2(c / n) for c in counts if c)


def unknown_group(path: Path, size: int | None = None) -> str:
    """Classify *why* a file could not be typed.

    ``unknown:random`` requires the head, middle AND tail samples to all look
    like random data (entropy >= 7.9 bits/byte): such a file carries no
    recognizable structure or metadata anywhere we looked.
    """
    if size is None:
        try:
            size = path.stat().st_size
        except OSError:
            return GROUP_OTHER
    if size == 0:
        return GROUP_EMPTY
    samples: list[bytes] = []
    try:
        with path.open("rb") as fh:
            for off in (0, max(0, size // 2 - _HEAD // 2), max(0, size - _HEAD)):
                fh.seek(off)
                samples.append(fh.read(_HEAD))
    except OSError:
        return GROUP_OTHER
    samples = [s for s in samples if s]
    if not samples:
        return GROUP_EMPTY
    if all(s.count(0) == len(s) for s in samples):
        return GROUP_ZERO
    if all(len(s) >= 1024 and _entropy(s) >= _RANDOM_ENTROPY for s in samples):
        return GROUP_RANDOM
    return GROUP_OTHER


def run(work_dir: str, *, force: bool = False, limit: int | None = None) -> int:
    """Identify all scanned records. Returns count identified."""
    inv_path = Path(work_dir) / "inventory.jsonl"
    records = inventory.read_records(inv_path)

    todo = [
        r
        for r in records
        if force or r.status == inventory.STATUS_SCANNED or r.type == types.UNKNOWN
    ]
    if limit is not None:
        todo = todo[:limit]

    progress = Progress(len(todo), "identify")
    n = 0
    for rec in todo:
        type_id, conf = detect(Path(rec.src))
        rec.type = type_id
        rec.mime = types.mime_for(type_id)
        rec.ext = types.ext_for(type_id)
        rec.id_confidence = round(conf, 3)
        rec.group = (
            unknown_group(Path(rec.src), rec.size) if type_id == types.UNKNOWN else ""
        )
        rec.status = inventory.STATUS_IDENTIFIED
        n += 1
        progress.tick()
    progress.done()

    inventory.write_records(inv_path, records)
    return n
