"""Local, code-generated fixtures for the email extractor tests only.

Nothing here is imported by ``namerescue`` — these are independent ground
truth, not derived from the code under test (mirrors the spirit of
``tests/fixtures/make_fixtures.py``, but kept private to this WP per the
orchestration constraint: shared fixture file is off-limits).

The ``.msg`` builder hand-assembles a *real*, minimally valid OLE2 compound
file (not just a magic-byte stub): a single FAT sector, one directory
sector (root + three stream entries chained via sid_right), and three
property streams padded to 4096 bytes each so they land in regular FAT
sectors rather than the MiniFAT (avoids having to also hand-build a mini
FAT chain for the fixture). See ``docs/extractors/email_msg.md`` for the
property-tag reference.
"""

from __future__ import annotations

import random
import struct
from datetime import datetime, timezone
from pathlib import Path

# --------------------------------------------------------------------------
# eml
# --------------------------------------------------------------------------


def make_eml(
    *,
    subject: str | None = "Budget Review",
    from_: str | None = "Jane Doe <jane@example.com>",
    date: str | None = "Tue, 08 Jul 2026 10:15:00 +0000",
    to: str | None = "Team <team@example.com>",
    body: str = "See attached.\n",
    extra_headers: str = "",
) -> bytes:
    """Build well-formed RFC 5322 bytes; omit any header by passing None."""
    lines = []
    if date is not None:
        lines.append(f"Date: {date}")
    if from_ is not None:
        lines.append(f"From: {from_}")
    if to is not None:
        lines.append(f"To: {to}")
    if subject is not None:
        lines.append(f"Subject: {subject}")
    if extra_headers:
        lines.append(extra_headers.rstrip("\r\n"))
    header_block = "\r\n".join(lines)
    return (header_block + "\r\n\r\n" + body).encode("utf-8")


def make_eml_encoded_subject(subject_text: str, **kw: object) -> bytes:
    """Well-formed eml whose Subject is RFC 2047 encoded-word (UTF-8/B)."""
    from email.header import Header

    encoded = str(Header(subject_text, "utf-8"))
    return make_eml(subject=encoded, **kw)  # type: ignore[arg-type]


def make_eml_with_leading_garbage(lead: int = 10 * 1024, seed: int = 7) -> bytes:
    """Real headers preceded by ``lead`` bytes of deterministic binary noise
    (simulates a recovery tool gluing an unrelated fragment in front)."""
    rng = random.Random(seed)
    garbage = bytes(rng.randrange(1, 255) for _ in range(lead))
    return garbage + make_eml()


def make_eml_no_date() -> bytes:
    return make_eml(date=None)


def make_eml_magic_plus_random(n: int = 4096, seed: int = 123) -> bytes:
    """A plausible RFC 5322 opening line, then deterministic random bytes
    with no further coherent header lines (the 'magic + garbage' case)."""
    rng = random.Random(seed)
    return b"Received: from mail.example.com\r\n" + bytes(rng.randbytes(n))


def truncate_pct(data: bytes, pct: float = 0.6) -> bytes:
    return data[: int(len(data) * pct)]


# --------------------------------------------------------------------------
# msg (OLE)
# --------------------------------------------------------------------------

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_SECTOR = 512
_ENDOFCHAIN = 0xFFFFFFFE
_FREESECT = 0xFFFFFFFF
_FATSECT = 0xFFFFFFFD
_NOSTREAM = 0xFFFFFFFF
_STGTY_STREAM = 2
_STGTY_ROOT = 5
_STREAM_SIZE = 4096  # >= MiniFAT cutoff -> forces plain-FAT allocation
_STREAM_SECTORS = _STREAM_SIZE // _SECTOR

_FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)


def _dir_entry(
    name: str,
    entry_type: int,
    color: int,
    sid_left: int,
    sid_right: int,
    sid_child: int,
    isect_start: int,
    size: int,
) -> bytes:
    name_utf16 = name.encode("utf-16-le") + b"\x00\x00"
    if len(name_utf16) > 64:
        raise ValueError("directory entry name too long for a 64-byte slot")
    name_raw = name_utf16.ljust(64, b"\x00")
    return struct.pack(
        "<64sHBBIII16sIQQIII",
        name_raw,
        len(name_utf16),
        entry_type,
        color,
        sid_left,
        sid_right,
        sid_child,
        b"\x00" * 16,  # clsid
        0,  # dwUserFlags
        0,
        0,  # createTime, modifyTime
        isect_start,
        size,
        0,  # sizeHigh
    )


def _pack_fat(entries: list[int]) -> bytes:
    padded = entries + [_FREESECT] * (128 - len(entries))
    return struct.pack("<128L", *padded)


def _chain(start: int, n: int) -> list[int]:
    return [start + i + 1 for i in range(n - 1)] + [_ENDOFCHAIN]


def build_msg_bytes(
    *,
    subject: str | None = "Budget Review",
    sender_name: str | None = "Jane Doe",
    submit_time: datetime | None = datetime(2026, 7, 8, 10, 15, tzinfo=timezone.utc),
) -> bytes:
    """Hand-assemble a minimal but genuinely olefile-navigable .msg.

    Any of ``subject`` / ``sender_name`` / ``submit_time`` may be None, in
    which case that property stream is omitted from the directory (only the
    remaining ones are written).
    """
    streams: list[tuple[str, bytes]] = []
    if subject is not None:
        streams.append(
            ("__substg1.0_0037001F", (subject.encode("utf-16-le") + b"\x00\x00").ljust(_STREAM_SIZE, b"\x00"))
        )
    if sender_name is not None:
        streams.append(
            (
                "__substg1.0_0C1A001F",
                (sender_name.encode("utf-16-le") + b"\x00\x00").ljust(_STREAM_SIZE, b"\x00"),
            )
        )
    if submit_time is not None:
        ticks = int((submit_time - _FILETIME_EPOCH).total_seconds() * 10_000_000)
        streams.append(("__substg1.0_00390040", struct.pack("<Q", ticks).ljust(_STREAM_SIZE, b"\x00")))

    dir_sector = 1
    next_sector = 2
    fat_entries: list[int] = [_FATSECT, _ENDOFCHAIN]  # sector 0 (FAT), sector 1 (directory)
    entries: list[bytes] = []
    root_child = _NOSTREAM if not streams else 1  # sid 1 is the first stream, if any

    body_chunks: list[bytes] = []
    for i, (name, data) in enumerate(streams):
        sid = i + 1
        start = next_sector
        fat_entries += _chain(start, _STREAM_SECTORS)
        next_sector += _STREAM_SECTORS
        sid_right = sid + 1 if i + 1 < len(streams) else _NOSTREAM
        entries.append(_dir_entry(name, _STGTY_STREAM, 1, _NOSTREAM, sid_right, _NOSTREAM, start, len(data)))
        body_chunks.append(data)

    root = _dir_entry("Root Entry", _STGTY_ROOT, 1, _NOSTREAM, _NOSTREAM, root_child, _ENDOFCHAIN, 0)
    directory = (root + b"".join(entries)).ljust(_SECTOR, b"\x00")
    # Pad the directory sector out to a whole number of 128-byte entries if needed.
    if len(directory) % _SECTOR:
        directory = directory.ljust((len(directory) // _SECTOR + 1) * _SECTOR, b"\x00")

    header = struct.pack(
        "<8s16sHHHHHHLLLLLLLLLL",
        _OLE_MAGIC,
        b"\x00" * 16,  # header clsid
        0x003E,  # minor_version
        3,  # dll_version (512-byte sectors)
        0xFFFE,  # byte_order
        9,  # sector_shift -> 512
        6,  # mini_sector_shift -> 64
        0,  # reserved1
        0,  # reserved2
        0,  # num_dir_sectors (must be 0 for v3)
        1,  # num_fat_sectors
        dir_sector,  # first_dir_sector
        0,  # transaction_signature_number
        0x1000,  # mini_stream_cutoff_size
        _ENDOFCHAIN,  # first_mini_fat_sector (unused)
        0,  # num_mini_fat_sectors
        _ENDOFCHAIN,  # first_difat_sector (unused, fits in header DIFAT)
        0,  # num_difat_sectors
    )
    difat = struct.pack("<109L", 0, *([_FREESECT] * 108))  # entry 0 = the one FAT sector
    header += difat
    assert len(header) == _SECTOR

    return header + _pack_fat(fat_entries) + directory + b"".join(body_chunks)


def make_msg(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(build_msg_bytes())
    return p


def make_msg_magic_plus_random(path: str | Path, n: int = 4096, seed: int = 99) -> Path:
    """Correct OLE magic followed by deterministic random bytes (not a
    navigable compound file) - the 'magic + garbage, must not crash' case."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    p.write_bytes(_OLE_MAGIC + bytes(rng.randbytes(n)))
    return p
