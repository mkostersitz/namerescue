"""Extractor: archives (zip, 7z, rar) -- list-only.

WP-09. **List-only: member content is never extracted to disk, and nested
archives are never recursed into.** ``identify`` has already routed OOXML
zips (docx/xlsx/pptx) to the ``ooxml`` extractor, so any zip reaching this
module is a generic/plain archive.

The three types share one module because they overlap heavily in evidence
strategy (comment / root-dir / member listing / size descriptor). ``extract``
receives only ``(path, size)`` -- no type id -- so the format is sniffed from
the leading magic bytes, mirroring ``identify.detect``.

Evidence strategy, in priority order (see ``_finalize``):

1. **Archive comment (High)** -- zip end-of-central-directory comment, when
   it decodes to >= 3 words of clean text. (No rar comment support: RAR
   comments are stored compressed and decoding them would require an actual
   decompressor, out of scope for a listing-only extractor.)
2. **Single root directory (High)** -- every non-junk member lives under one
   shared top-level path segment and at least one member is nested (proves
   it is a directory, not a lone top-level file) -> candidate is that
   segment's raw name. Very common for source/download archives
   (``myproject-1.2/...``).
3. **Prominent members (Medium)** -- otherwise, top-level entries (files or
   dirs) ranked by aggregate size; candidate is ``"archive {n1} {n2} {n3}"``
   from the top three stems.
4. **Descriptor (Low)** -- always appended as a lower-priority fallback
   candidate: ``"archive {n} files {size}MB"``.

``fields`` always carries ``member_count``, ``total_uncompressed``,
``root_dirs``, ``comment``, ``top_members`` (top 10 by size) when available,
so the report can show them regardless of which candidate won.

Implementation notes / caps:

- zip: stdlib ``zipfile`` for the intact-central-directory path (library IO
  is exempt from the manual read caps below -- central directories are
  small). On ``BadZipFile`` (truncated central directory, the classic
  recovered-zip failure) falls back to scanning the first 8 MB for local
  file header signatures (``PK\\x03\\x04``) to reconstruct a partial
  listing; ``damaged=True`` even if zero headers are recoverable (a Low
  descriptor candidate is still emitted -- see ``_finalize``).
- 7z: ``py7zr`` for listing only (``SevenZipFile.list()`` parses headers
  without decompressing member content). The real file list lives at the
  *end* of a 7z stream, so a truncated file almost always fails to parse at
  all; any open/parse failure is treated as ``damaged=True`` with an empty
  member listing (a valid-but-empty 7z, by contrast, parses fine and is
  *not* marked damaged).
- rar: no library, no ``unrar.exe`` -- a hand-rolled block-header walk over
  the first 8 MB, understanding just enough of RAR4 (``Rar!\\x1a\\x07\\x00``)
  and RAR5 (``Rar!\\x1a\\x07\\x01\\x00``) framing to pull file names + sizes
  from ``FILE_HEAD`` blocks. Every field read is bounds-checked against the
  loaded buffer; a block that would read past it stops the walk with
  ``damaged=True`` (unless the file is larger than what we loaded, in which
  case stopping at the cap is not itself evidence of corruption). Encrypted
  headers or unsupported block shapes simply yield fewer/no names, not a
  crash.
- Caps: 8 MB head reads for all manual (non-library) parsing paths. No tail
  reads are used -- both the zip local-header scan and the rar block walk
  are sequential from offset 0, so a tail window would not help recover
  additional names.
- Junk members (``__MACOSX``, ``.DS_Store``, ``Thumbs.db``, at any path
  depth) are excluded from every candidate-building step, but still counted
  in ``member_count``/``total_uncompressed`` for the report.
"""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path

import py7zr

from ..core.plugin import BAND_HIGH, BAND_LOW, BAND_MEDIUM, Evidence, Extractor, NameCandidate

_HEAD_CAP = 8 * 1024 * 1024  # 8 MB: manual (non-library) parsing paths only
_STEM_MAX = 100
_MAX_NAME_LEN = 1024  # sanity bound on a single recovered member name
_MAX_TOP_MEMBERS = 10
_MAX_RAR_BLOCKS = 200_000  # hard iteration cap against pathological input

_JUNK_NAMES = {"__MACOSX", ".DS_Store", "Thumbs.db"}

_ZIP_MAGIC_2_4 = (b"\x03\x04", b"\x05\x06", b"\x07\x08")
_ZIP_LOCAL_SIG = b"PK\x03\x04"
_7Z_MAGIC = b"7z\xbc\xaf\x27\x1c"
_RAR4_MAGIC = b"Rar!\x1a\x07\x00"
_RAR5_MAGIC = b"Rar!\x1a\x07\x01\x00"

# RAR4 FILE_HEAD fixed fields (after the 7-byte common header), see
# _walk_rar4 for the field-by-field offsets.
_RAR4_COMMON_LEN = 7
_RAR4_FILE_FIXED_LEN = 25
_RAR4_FILE_HEAD = 0x74
_RAR4_ENDARC_HEAD = 0x7B
_RAR4_LHD_LARGE = 0x0100

_RAR5_FILE_TYPE = 2
_RAR5_ENDARC_TYPE = 5
_RAR5_HFL_EXTRA = 0x0001
_RAR5_HFL_DATA = 0x0002
_RAR5_FHFL_MTIME = 0x0002
_RAR5_FHFL_CRC32 = 0x0004


# --------------------------------------------------------------------------
# Small shared helpers
# --------------------------------------------------------------------------


def _is_junk(name: str) -> bool:
    norm = name.replace("\\", "/").strip("/")
    if not norm:
        return True
    return any(part in _JUNK_NAMES for part in norm.split("/"))


def _truncate_stem(text: str, limit: int = _STEM_MAX) -> str:
    s = " ".join(text.split())
    if len(s) <= limit:
        return s
    cut = s[:limit]
    return cut.rsplit(" ", 1)[0] if " " in cut else cut


def _clean_comment(raw: bytes) -> str | None:
    if not raw:
        return None
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return None
    if len(text.split()) < 3:
        return None
    printable = sum(1 for c in text if c.isprintable() or c in "\t\n\r")
    if printable < len(text) * 0.6:
        return None
    return text


def _aggregate_top_level(entries: list[tuple[str, int, bool]]) -> tuple[dict[str, int], bool]:
    """Sum size by top-level path segment; report whether any entry nests
    below its top-level segment (proof the top level is a real directory,
    not just a lone file)."""
    agg: dict[str, int] = {}
    has_nesting = False
    for name, size, _is_dir in entries:
        norm = name.replace("\\", "/").strip("/")
        if not norm:
            continue
        if "/" in norm:
            has_nesting = True
            top = norm.split("/", 1)[0]
        else:
            top = norm
        agg[top] = agg.get(top, 0) + max(size, 0)
    return agg, has_nesting


def _finalize(
    files: list[tuple[str, int, bool]],
    comment: bytes | None,
    damaged: bool,
    source_prefix: str,
) -> Evidence:
    """Build ``Evidence`` from a raw member listing shared by zip/7z/rar."""
    ev = Evidence()
    ev.damaged = damaged

    non_junk = [(n, s, d) for n, s, d in files if not _is_junk(n)]
    file_entries = [(n, s) for n, s, d in non_junk if not d]
    member_count = len(file_entries)
    total_uncompressed = sum(s for _, s in file_entries)

    root_agg, has_nesting = _aggregate_top_level(non_junk)

    top_members = sorted(file_entries, key=lambda t: t[1], reverse=True)[:_MAX_TOP_MEMBERS]

    ev.fields["member_count"] = str(member_count)
    ev.fields["total_uncompressed"] = str(total_uncompressed)
    ev.fields["root_dirs"] = ", ".join(sorted(root_agg))
    clean_comment = _clean_comment(comment) if comment else None
    ev.fields["comment"] = clean_comment or ""
    ev.fields["top_members"] = "; ".join(f"{n} ({s})" for n, s in top_members)

    if clean_comment:
        ev.candidates.append(
            NameCandidate(_truncate_stem(clean_comment), BAND_HIGH, f"{source_prefix}-comment")
        )
    elif has_nesting and len(root_agg) == 1:
        root_name = next(iter(root_agg))
        ev.candidates.append(
            NameCandidate(_truncate_stem(root_name), BAND_HIGH, f"{source_prefix}-root-dir")
        )
    elif root_agg:
        top3 = sorted(root_agg.items(), key=lambda kv: kv[1], reverse=True)[:3]
        stems = [Path(n).stem or n for n, _ in top3]
        name = _truncate_stem("archive " + " ".join(stems))
        ev.candidates.append(NameCandidate(name, BAND_MEDIUM, f"{source_prefix}-members"))

    mb = total_uncompressed / 1_000_000
    descriptor = f"archive {member_count} files {mb:.1f}MB"
    ev.candidates.append(NameCandidate(descriptor, BAND_LOW, f"{source_prefix}-descriptor"))

    return ev


# --------------------------------------------------------------------------
# zip
# --------------------------------------------------------------------------


def _scan_zip_local_headers(head: bytes) -> list[tuple[str, int]]:
    """Reconstruct a partial listing from local file headers when the
    central directory is gone (truncated/damaged zip). Bounded to ``head``
    (<= _HEAD_CAP bytes); never reads past it."""
    results: list[tuple[str, int]] = []
    n = len(head)
    pos = 0
    while len(results) < 5000:
        idx = head.find(_ZIP_LOCAL_SIG, pos)
        if idx == -1 or idx + 30 > n:
            break
        try:
            name_len, extra_len = struct.unpack_from("<HH", head, idx + 26)
            uncompressed = struct.unpack_from("<I", head, idx + 22)[0]
        except struct.error:
            pos = idx + 4
            continue
        name_start = idx + 30
        name_end = name_start + name_len
        if name_len <= 0 or name_len > _MAX_NAME_LEN or name_end > n:
            pos = idx + 4
            continue
        raw_name = head[name_start:name_end]
        try:
            name = raw_name.decode("utf-8")
        except UnicodeDecodeError:
            name = raw_name.decode("latin-1")
        name = name.strip()
        if not name or "\x00" in name:
            pos = idx + 4
            continue
        results.append((name, uncompressed))
        pos = name_end + extra_len if name_end + extra_len <= n else name_end
    return results


def _salvage_zip(head: bytes) -> Evidence:
    entries = _scan_zip_local_headers(head)
    files = [(name, size, False) for name, size in entries]
    return _finalize(files, None, True, "zip-salvage")


def _extract_zip(path: str, head: bytes) -> Evidence:
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            comment = zf.comment
    except (zipfile.BadZipFile, OSError, EOFError, NotImplementedError, struct.error):
        return _salvage_zip(head)
    files = [(i.filename, max(i.file_size, 0), i.is_dir()) for i in infos]
    return _finalize(files, comment, False, "zip")


# --------------------------------------------------------------------------
# 7z
# --------------------------------------------------------------------------


def _extract_7z(path: str) -> Evidence:
    try:
        with py7zr.SevenZipFile(path, "r") as zf:
            infos = zf.list()
    except Exception:  # noqa: BLE001 - unreadable/malformed header: damaged
        return _finalize([], None, True, "7z")
    files = [(fi.filename, max(int(fi.uncompressed or 0), 0), bool(fi.is_directory)) for fi in infos]
    return _finalize(files, None, False, "7z")


# --------------------------------------------------------------------------
# rar4 -- hand-rolled block-header walk (no rarfile/unrar dependency)
# --------------------------------------------------------------------------


def _walk_rar4(head: bytes, size: int) -> tuple[list[tuple[str, int]], bool]:
    entries: list[tuple[str, int]] = []
    n = len(head)
    pos = len(_RAR4_MAGIC)
    truncated = False

    for _ in range(_MAX_RAR_BLOCKS):
        if pos >= n:
            break
        if pos + _RAR4_COMMON_LEN > n:
            truncated = True
            break
        head_type = head[pos + 2]
        try:
            head_flags, head_size = struct.unpack_from("<HH", head, pos + 3)
        except struct.error:
            truncated = True
            break
        if head_size < _RAR4_COMMON_LEN:
            truncated = True
            break

        if head_type == _RAR4_FILE_HEAD:
            base = pos + _RAR4_COMMON_LEN
            fixed_end = base + _RAR4_FILE_FIXED_LEN
            if fixed_end > n:
                truncated = True
                break
            try:
                pack_size, unp_size = struct.unpack_from("<II", head, base)
                name_len = struct.unpack_from("<H", head, base + 19)[0]
            except struct.error:
                truncated = True
                break
            name_start = fixed_end
            high_pack = 0
            if head_flags & _RAR4_LHD_LARGE:
                if fixed_end + 8 > n:
                    truncated = True
                    break
                high_pack = struct.unpack_from("<I", head, fixed_end)[0]
                name_start = fixed_end + 8
            name_end = name_start + name_len
            if name_len <= 0 or name_len > _MAX_NAME_LEN or name_end > n:
                truncated = True
                break
            raw_name = head[name_start:name_end]
            try:
                name = raw_name.decode("utf-8")
            except UnicodeDecodeError:
                name = raw_name.decode("latin-1")
            name = name.split("\x00", 1)[0].strip()
            if name:
                entries.append((name, unp_size))
            next_pos = pos + head_size + pack_size + (high_pack << 32)
        elif head_type == _RAR4_ENDARC_HEAD:
            break
        else:
            next_pos = pos + head_size

        if next_pos <= pos:
            truncated = True
            break
        if next_pos > n:
            truncated = size <= n
            break
        pos = next_pos

    return entries, truncated


def _extract_rar4(head: bytes, size: int) -> Evidence:
    entries, truncated = _walk_rar4(head, size)
    files = [(name, size_, False) for name, size_ in entries]
    return _finalize(files, None, truncated, "rar4")


# --------------------------------------------------------------------------
# rar5 -- hand-rolled vint-framed block walk
# --------------------------------------------------------------------------


def _read_vint(buf: bytes, pos: int) -> tuple[int, int] | None:
    value = 0
    shift = 0
    n = len(buf)
    for _ in range(10):  # 10 * 7 bits comfortably covers any real vint
        if pos >= n:
            return None
        b = buf[pos]
        pos += 1
        value |= (b & 0x7F) << shift
        if not (b & 0x80):
            return value, pos
        shift += 7
    return None


def _walk_rar5(head: bytes, size: int) -> tuple[list[tuple[str, int]], bool]:
    entries: list[tuple[str, int]] = []
    n = len(head)
    pos = len(_RAR5_MAGIC)
    truncated = False

    for _ in range(_MAX_RAR_BLOCKS):
        if pos >= n:
            break
        if pos + 4 > n:
            truncated = True
            break
        pos += 4  # CRC32 of the header, not validated

        r = _read_vint(head, pos)
        if r is None:
            truncated = True
            break
        header_size, pos = r
        header_start = pos
        header_end = header_start + header_size
        if header_size <= 0 or header_end > n:
            truncated = True
            break

        p = header_start

        r = _read_vint(head, p)
        if r is None or r[1] > header_end:
            truncated = True
            break
        header_type, p = r

        r = _read_vint(head, p)
        if r is None or r[1] > header_end:
            truncated = True
            break
        header_flags, p = r

        extra_area_size = 0
        data_size = 0
        if header_flags & _RAR5_HFL_EXTRA:
            r = _read_vint(head, p)
            if r is None or r[1] > header_end:
                truncated = True
                break
            extra_area_size, p = r
        if header_flags & _RAR5_HFL_DATA:
            r = _read_vint(head, p)
            if r is None or r[1] > header_end:
                truncated = True
                break
            data_size, p = r

        if header_type == _RAR5_FILE_TYPE:
            ok, p, name, unp_size = _parse_rar5_file_fields(head, p, header_end)
            if not ok:
                truncated = True
                break
            if name:
                entries.append((name, unp_size))
        elif header_type == _RAR5_ENDARC_TYPE:
            break

        next_pos = header_end + extra_area_size + data_size
        if next_pos <= pos:
            truncated = True
            break
        if next_pos > n:
            truncated = size <= n
            break
        pos = next_pos

    return entries, truncated


def _parse_rar5_file_fields(
    head: bytes, p: int, header_end: int
) -> tuple[bool, int, str | None, int]:
    """Parse the RAR5 file-header type-specific fields starting at ``p``.

    Returns ``(ok, new_pos, name_or_none, unpacked_size)``."""
    r = _read_vint(head, p)  # FileFlags
    if r is None or r[1] > header_end:
        return False, p, None, 0
    file_flags, p = r

    r = _read_vint(head, p)  # UnpackedSize
    if r is None or r[1] > header_end:
        return False, p, None, 0
    unp_size, p = r

    r = _read_vint(head, p)  # Attributes
    if r is None or r[1] > header_end:
        return False, p, None, 0
    _, p = r

    if file_flags & _RAR5_FHFL_MTIME:
        p += 4
        if p > header_end:
            return False, p, None, 0
    if file_flags & _RAR5_FHFL_CRC32:
        p += 4
        if p > header_end:
            return False, p, None, 0

    r = _read_vint(head, p)  # CompressionInfo
    if r is None or r[1] > header_end:
        return False, p, None, 0
    _, p = r

    r = _read_vint(head, p)  # HostOS
    if r is None or r[1] > header_end:
        return False, p, None, 0
    _, p = r

    r = _read_vint(head, p)  # NameLength
    if r is None or r[1] > header_end:
        return False, p, None, 0
    name_len, p = r

    name_end = p + name_len
    if name_len <= 0 or name_len > _MAX_NAME_LEN or name_end > header_end:
        return False, p, None, 0
    raw_name = head[p:name_end]
    try:
        name = raw_name.decode("utf-8")
    except UnicodeDecodeError:
        name = raw_name.decode("latin-1", "replace")
    name = name.split("\x00", 1)[0].strip()
    return True, name_end, (name or None), unp_size


def _extract_rar5(head: bytes, size: int) -> Evidence:
    entries, truncated = _walk_rar5(head, size)
    files = [(name, size_, False) for name, size_ in entries]
    return _finalize(files, None, truncated, "rar5")


# --------------------------------------------------------------------------
# Dispatch
# --------------------------------------------------------------------------


class ArchiveExtractor(Extractor):
    """List-only archive extractor: zip, 7z, rar. Format is sniffed from
    the magic bytes since ``extract`` receives no type id."""

    types = {"zip", "7z", "rar"}

    def extract(self, path: str, size: int) -> Evidence:
        try:
            with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
                head = fh.read(_HEAD_CAP)
        except OSError:
            return Evidence()
        if not head:
            return Evidence()

        try:
            if head[:6] == _7Z_MAGIC:
                return _extract_7z(path)
            if head[:8] == _RAR5_MAGIC:
                return _extract_rar5(head, size)
            if head[:7] == _RAR4_MAGIC:
                return _extract_rar4(head, size)
            if head[:2] == b"PK" and head[2:4] in _ZIP_MAGIC_2_4:
                return _extract_zip(path, head)
        except Exception:  # noqa: BLE001 - contract: never raise out of extract()
            return Evidence()
        return Evidence()  # unrecognized despite being routed here: nothing to do


EXTRACTOR = ArchiveExtractor()
