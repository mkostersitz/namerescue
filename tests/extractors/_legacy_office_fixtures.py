"""Private, code-generated fixtures for the legacy-office extractor tests
(WP-02). Not shared with ``tests/fixtures/make_fixtures.py`` -- these are
scoped to this extractor's own test module.

Building real OLE (CFBF/Compound File Binary Format) containers requires a
writer, and ``olefile`` (our only allowed dependency) can only *read*
existing containers, or replace an existing stream's bytes in place -- it
cannot create one from scratch. So this module hand-assembles a minimal,
spec-conformant CFBF file: one FAT sector, one (or more) directory
sector(s), and one data-sector range per named stream. Every stream is
padded to >= 4096 bytes (the standard MiniFAT cutoff) so everything is
allocated from the regular FAT and no MiniFAT/ministream needs to be
implemented -- keeping this writer small while still producing a file
``olefile`` opens and parses like a real one (verified against
``olefile.OleFileIO`` while developing this module).

Everything here is deterministic (no randomness beyond a seeded PRNG where
requested) and each fixture is well under 50 KB.
"""

from __future__ import annotations

import random
import struct
from datetime import datetime
from pathlib import Path

# --------------------------------------------------------------------------
# CFBF (OLE2 compound file) writer
# --------------------------------------------------------------------------

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_FREESECT = 0xFFFFFFFF
_ENDOFCHAIN = 0xFFFFFFFE
_FATSECT = 0xFFFFFFFD
_SECTOR = 512
_MINI_CUTOFF = 4096

# MS-OLEPS well-known format IDs.
SUMMARY_FMTID = bytes(
    [0xE0, 0x85, 0x9F, 0xF2, 0xF9, 0x4F, 0x68, 0x10, 0xAB, 0x91, 0x08, 0x00, 0x2B, 0x27, 0xB3, 0xD9]
)
DOCSUM_FMTID = bytes(
    [0x02, 0xD5, 0xCD, 0xD5, 0x9C, 0x2E, 0x1B, 0x10, 0x93, 0x97, 0x08, 0x00, 0x2B, 0x2C, 0xF9, 0xAE]
)


def _name_field(name: str) -> tuple[bytes, int]:
    raw = name.encode("utf-16-le") + b"\x00\x00"
    if len(raw) > 64:
        raise ValueError("stream/storage name too long for a CFBF directory entry")
    namelen = len(raw)  # includes the null terminator, in bytes
    return raw + b"\x00" * (64 - len(raw)), namelen


def build_ole(streams: dict[str, bytes]) -> bytes:
    """Hand-assemble a minimal, valid CFBF/OLE2 compound file.

    ``streams`` maps stream name -> raw content. All content is padded (with
    trailing zero bytes) up to at least 4096 bytes so every stream is
    allocated from the regular FAT chain (never the MiniFAT). Only a single
    FAT sector is written, so total sectors (FAT + directory + all stream
    data) must stay under 128 -- ample for these small fixtures.
    """
    names = list(streams.keys())
    padded: dict[str, bytes] = {}
    for name, data in streams.items():
        target = max(len(data), _MINI_CUTOFF)
        target = ((target + _SECTOR - 1) // _SECTOR) * _SECTOR
        padded[name] = data + b"\x00" * (target - len(data))

    dir_entries_per_sector = _SECTOR // 128
    n_entries = 1 + len(names)  # root + one entry per stream
    n_dir_sectors = (n_entries + dir_entries_per_sector - 1) // dir_entries_per_sector

    first_dir_sector = 1
    next_free_sector = 1 + n_dir_sectors

    stream_info: dict[str, tuple[int, int, int]] = {}
    for name in names:
        data = padded[name]
        num_sectors = len(data) // _SECTOR
        start = next_free_sector
        stream_info[name] = (start, num_sectors, len(data))
        next_free_sector += num_sectors

    total_sectors = next_free_sector
    fat_slots = _SECTOR // 4
    if total_sectors > fat_slots:
        raise ValueError("fixture too large for this single-FAT-sector writer")

    # --- directory entries -------------------------------------------------
    dir_entries: list[bytes] = []
    root_name, root_namelen = _name_field("Root Entry")
    root_child = 1 if names else 0xFFFFFFFF
    dir_entries.append(
        struct.pack(
            "<64sHBBIII16sIQQIII",
            root_name,
            root_namelen,
            5,  # STGTY_ROOT
            1,  # color: black
            0xFFFFFFFF,  # left sibling: none
            0xFFFFFFFF,  # right sibling: none
            root_child,  # child: first stream (linked-list chain via right-sibling)
            b"\x00" * 16,  # CLSID
            0,  # user flags
            0,  # created
            0,  # modified
            0xFFFFFFFE,  # isectStart: ENDOFCHAIN (no ministream)
            0,  # sizeLow
            0,  # sizeHigh
        )
    )
    for i, name in enumerate(names):
        start, _num_sectors, decl_size = stream_info[name]
        nm, nl = _name_field(name)
        right = i + 2 if i + 1 < len(names) else 0xFFFFFFFF
        dir_entries.append(
            struct.pack(
                "<64sHBBIII16sIQQIII",
                nm,
                nl,
                2,  # STGTY_STREAM
                1,  # color: black
                0xFFFFFFFF,  # left sibling: none
                right,  # right sibling: next stream in the chain, or none
                0xFFFFFFFF,  # child: none (not a storage)
                b"\x00" * 16,
                0,
                0,
                0,
                start,
                decl_size,
                0,
            )
        )
    while len(dir_entries) < n_dir_sectors * dir_entries_per_sector:
        dir_entries.append(b"\x00" * 128)  # STGTY_EMPTY padding entries
    dir_bytes = b"".join(dir_entries)

    # --- FAT sector ----------------------------------------------------------
    fat = [_FREESECT] * fat_slots
    fat[0] = _FATSECT
    for i in range(n_dir_sectors):
        sect = first_dir_sector + i
        fat[sect] = (first_dir_sector + i + 1) if i + 1 < n_dir_sectors else _ENDOFCHAIN
    for name in names:
        start, num_sectors, _decl = stream_info[name]
        for i in range(num_sectors):
            sect = start + i
            fat[sect] = (start + i + 1) if i + 1 < num_sectors else _ENDOFCHAIN
    fat_bytes = struct.pack("<%dI" % fat_slots, *fat)

    # --- header ----------------------------------------------------------------
    header = struct.pack(
        "<8s16sHHHHHHLLLLLLLLLL",
        _OLE_MAGIC,
        b"\x00" * 16,  # header CLSID
        0x003E,  # minor version
        0x0003,  # major version (3 -> 512-byte sectors)
        0xFFFE,  # byte order
        0x0009,  # sector shift (2^9 = 512)
        0x0006,  # mini sector shift (2^6 = 64)
        0,  # reserved1
        0,  # reserved2
        0,  # number of directory sectors (must be 0 for major version 3)
        1,  # number of FAT sectors
        first_dir_sector,
        0,  # transaction signature
        _MINI_CUTOFF,
        0xFFFFFFFE,  # first mini FAT sector: ENDOFCHAIN (unused)
        0,  # number of mini FAT sectors
        0xFFFFFFFE,  # first DIFAT sector: ENDOFCHAIN (unused)
        0,  # number of DIFAT sectors
    )
    difat = [0] + [_FREESECT] * 108
    header += struct.pack("<109I", *difat)
    assert len(header) == 512

    body = fat_bytes + dir_bytes
    for name in names:
        body += padded[name]
    return header + body


# --------------------------------------------------------------------------
# MS-OLEPS property-set stream builder (SummaryInformation /
# DocumentSummaryInformation)
# --------------------------------------------------------------------------


def _vt_lpstr(text: str) -> bytes:
    raw = text.encode("cp1252", "replace") + b"\x00"
    body = struct.pack("<II", 30, len(raw)) + raw  # VT_LPSTR
    pad = (-len(body)) % 4
    return body + b"\x00" * pad


def _vt_filetime(dt: datetime) -> bytes:
    delta = dt - datetime(1601, 1, 1)
    ticks = int(delta.total_seconds() * 10_000_000)
    return struct.pack("<III", 64, ticks & 0xFFFFFFFF, (ticks >> 32) & 0xFFFFFFFF)  # VT_FILETIME


def build_property_set_stream(fmtid: bytes, properties: list[tuple[int, bytes]]) -> bytes:
    """Build one MS-OLEPS PropertySetStream containing a single property set.

    ``properties`` is a list of ``(property_id, encoded_value)`` pairs, where
    each encoded value already includes its 4-byte VT type prefix (see
    ``_vt_lpstr`` / ``_vt_filetime``).
    """
    header = struct.pack("<HH", 0xFFFE, 0x0000)  # byte order, version
    header += struct.pack("<I", 0x00020006)  # system identifier (arbitrary)
    header += b"\x00" * 16  # CLSID
    header += struct.pack("<I", 1)  # NumPropertySets
    header += fmtid
    offset0 = len(header) + 4
    header += struct.pack("<I", offset0)
    assert len(header) == offset0

    id_offset_entries = b""
    values_bytes = b""
    cursor = 8 + 8 * len(properties)
    for pid, value_bytes in properties:
        id_offset_entries += struct.pack("<II", pid, cursor)
        values_bytes += value_bytes
        cursor += len(value_bytes)
    propset = struct.pack("<II", cursor, len(properties)) + id_offset_entries + values_bytes
    return header + propset


def summary_information_stream(
    title: str | None = None, author: str | None = None, created: datetime | None = None
) -> bytes:
    props: list[tuple[int, bytes]] = []
    if title is not None:
        props.append((2, _vt_lpstr(title)))
    if author is not None:
        props.append((4, _vt_lpstr(author)))
    if created is not None:
        props.append((12, _vt_filetime(created)))
    return build_property_set_stream(SUMMARY_FMTID, props)


# --------------------------------------------------------------------------
# Legacy content-stream builders (BIFF / PPT record scanning targets)
# --------------------------------------------------------------------------


def boundsheet_record(name: str) -> bytes:
    """One BIFF8 BOUNDSHEET (0x0085) record for ``name`` (ANSI/compressed)."""
    name_bytes = name.encode("cp1252")
    data = struct.pack("<IBB", 0, 0x00, 0x00) + bytes([len(name_bytes), 0x00]) + name_bytes
    return struct.pack("<HH", 0x0085, len(data)) + data


def workbook_stream(sheet_names: list[str]) -> bytes:
    """A ``Workbook`` stream body: a run of BOUNDSHEET records."""
    return b"".join(boundsheet_record(n) for n in sheet_names)


def ppt_text_chars_atom(text: str) -> bytes:
    body = text.encode("utf-16-le")
    header = struct.pack("<HHI", 0x0000, 0x0FA0, len(body))
    return header + body


def ppt_document_stream(text: str) -> bytes:
    return ppt_text_chars_atom(text)


def word_document_stream(text: str, lead_padding: int = 512) -> bytes:
    """A ``WordDocument`` stream body: zero padding (standing in for the FIB
    the real extractor doesn't parse) followed by plain cp1252 text.
    """
    return b"\x00" * lead_padding + text.encode("cp1252")


# --------------------------------------------------------------------------
# Whole-file fixture builders
# --------------------------------------------------------------------------


def make_ole_doc_with_title(
    path: str | Path, title: str, created: datetime, body_text: str | None = None
) -> Path:
    streams = {"\x05SummaryInformation": summary_information_stream(title=title, created=created)}
    if body_text is not None:
        streams["WordDocument"] = word_document_stream(body_text)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(build_ole(streams))
    return p


def make_ole_xls_with_sheets(path: str | Path, sheet_names: list[str]) -> Path:
    streams = {"Workbook": workbook_stream(sheet_names)}
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(build_ole(streams))
    return p


def make_ole_ppt_with_text(path: str | Path, text: str) -> Path:
    streams = {"PowerPoint Document": ppt_document_stream(text)}
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(build_ole(streams))
    return p


def make_corrupt_ole_summary(path: str | Path, title: str, created: datetime) -> Path:
    """A "damaged OLE" fixture: the FAT sector and the directory sector are
    both zeroed (simulating lost allocation/directory metadata off a
    damaged disk), but the SummaryInformation property-set stream's own
    bytes -- which live in their own untouched data sector(s) -- survive
    intact. A normal ``olefile``-based read finds nothing (no directory
    entries to resolve); only a tolerant raw scan for the property-set
    signature can recover the title.
    """
    valid = build_ole({"\x05SummaryInformation": summary_information_stream(title=title, created=created)})
    corrupt = bytearray(valid)
    corrupt[512:1024] = b"\x00" * 512  # FAT sector
    corrupt[1024:1536] = b"\x00" * 512  # directory sector
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(bytes(corrupt))
    return p


def make_ole_magic_then_random(path: str | Path, n: int = 4096, seed: int = 42) -> Path:
    """Correct 8-byte OLE magic followed by deterministic random bytes --
    not a valid container at all beyond the signature.
    """
    rng = random.Random(seed)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(_OLE_MAGIC + bytes(rng.randbytes(n)))
    return p


def make_rtf_with_title(path: str | Path, title: str) -> Path:
    content = (
        r"{\rtf1\ansi\deff0"
        r"{\info{\title " + title + r"}{\author Recovery Test}}"
        r"{\fonttbl{\f0 Times New Roman;}}"
        r"\f0\fs24 Body text is irrelevant here.\par"
        r"}"
    ).encode("cp1252")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    return p


def make_rtf_body_only(path: str | Path, first_line: str) -> Path:
    content = (
        r"{\rtf1\ansi\deff0"
        r"{\fonttbl{\f0 Times New Roman;}}"
        r"\f0\fs24 " + first_line + r"\par"
        r"Second paragraph of filler text follows here.\par"
        r"}"
    ).encode("cp1252")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    return p


def make_rtf_magic_then_random(path: str | Path, n: int = 4096, seed: int = 7) -> Path:
    rng = random.Random(seed)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"{\\rtf1" + bytes(rng.randbytes(n)))
    return p
