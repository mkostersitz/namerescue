"""Code-generated, local-only fixtures for the archive extractor tests
(WP-09). Everything here is built at runtime from stdlib ``zipfile`` /
``py7zr`` or hand-rolled RAR4/RAR5 block bytes -- nothing is committed as a
binary blob, nothing exceeds 50 KB, and generation is deterministic (any
randomness is seeded).

Kept local to ``tests/extractors`` (not merged into the shared
``tests/fixtures/make_fixtures.py``) per this work package's scope.
"""

from __future__ import annotations

import random
import struct
import zipfile
from pathlib import Path

import py7zr

# --------------------------------------------------------------------------
# zip
# --------------------------------------------------------------------------


def make_zip_single_root(path: str | Path) -> Path:
    """A zip whose members all live under one top-level directory, no
    comment -- the "single root directory" High-band case."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("photos-2019/img1.jpg", b"\xff\xd8" + b"j" * 3000)
        zf.writestr("photos-2019/img2.jpg", b"\xff\xd8" + b"k" * 1000)
        zf.writestr("photos-2019/notes.txt", b"vacation notes\n")
    return p


def make_zip_with_comment(path: str | Path) -> Path:
    """A zip carrying an EOCD comment of >= 3 clean words -- the comment
    High-band case, structured so the fallback (root-dir) path would give a
    *different* answer if comment handling were broken."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.comment = b"Family vacation photos summer"
        zf.writestr("misc/a.txt", b"a" * 200)
        zf.writestr("other/b.txt", b"b" * 100)
    return p


def make_zip_flat_truncated(path: str | Path, keep_fraction: float = 0.6) -> Path:
    """A well-formed zip with >= 3 flat (non-nested) top-level members,
    truncated so the central directory is gone but several local file
    headers remain intact -- the salvage/partial-listing Medium case.
    ``keep_fraction`` selects how much of the file survives."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    buf_path = p.with_suffix(".full.tmp")
    with zipfile.ZipFile(buf_path, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("notes.txt", b"n" * 2000)
        zf.writestr("data.csv", b"d" * 1500)
        zf.writestr("readme.md", b"r" * 500)
    full = buf_path.read_bytes()
    buf_path.unlink()
    p.write_bytes(full[: int(len(full) * keep_fraction)])
    return p


def make_zip_magic_plus_random(path: str | Path, seed: int = 3, n: int = 2000) -> Path:
    """Correct zip local-file-header magic followed by deterministic random
    bytes -- no valid structure at all."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    p.write_bytes(b"PK\x03\x04" + rng.randbytes(n))
    return p


def make_zip_nested(path: str | Path) -> Path:
    """A zip whose sole member is itself a zip file (zip-in-zip), to prove
    the extractor lists the outer archive only and never recurses."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    import io

    inner_buf = io.BytesIO()
    with zipfile.ZipFile(inner_buf, "w", zipfile.ZIP_DEFLATED) as inner:
        inner.writestr("secret-inner-file.txt", b"should never be seen directly\n")
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as outer:
        outer.writestr("bundle/inner.zip", inner_buf.getvalue())
        outer.writestr("bundle/readme.txt", b"outer readme\n")
    return p


def make_empty_file(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"")
    return p


# --------------------------------------------------------------------------
# 7z
# --------------------------------------------------------------------------


def make_7z_flat_members(path: str | Path) -> Path:
    """A py7zr-written 7z with flat (non-nested) members of distinct sizes
    -- the "prominent members" Medium-band case."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with py7zr.SevenZipFile(p, "w") as zf:
        zf.writestr(b"B" * 3000, "bigfile.dat")
        zf.writestr(b"S" * 1000, "small.txt")
        zf.writestr(b"T" * 500, "tiny.log")
    return p


def make_7z_single_root(path: str | Path) -> Path:
    """A py7zr-written 7z with every member under one top-level directory."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with py7zr.SevenZipFile(p, "w") as zf:
        zf.writestr(b"A" * 1200, "proj-1.0/main.py")
        zf.writestr(b"B" * 400, "proj-1.0/README.md")
    return p


def make_7z_truncated(path: str | Path, keep_fraction: float = 0.6) -> Path:
    """A well-formed 7z truncated so the (tail-resident) header/file list is
    destroyed. py7zr cannot parse this at all -- must not crash."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    full_path = p.with_suffix(".full.tmp")
    with py7zr.SevenZipFile(full_path, "w") as zf:
        zf.writestr(b"X" * 2000, "one.bin")
        zf.writestr(b"Y" * 1000, "two.bin")
    full = full_path.read_bytes()
    full_path.unlink()
    p.write_bytes(full[: int(len(full) * keep_fraction)])
    return p


def make_7z_magic_plus_random(path: str | Path, seed: int = 11, n: int = 2000) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    p.write_bytes(b"7z\xbc\xaf\x27\x1c" + rng.randbytes(n))
    return p


# --------------------------------------------------------------------------
# rar4 -- hand-built block headers (store-only entries), no unrar/rarfile
# --------------------------------------------------------------------------

_RAR4_MAGIC = b"Rar!\x1a\x07\x00"


def _rar4_common(head_type: int, flags: int, head_size: int) -> bytes:
    return struct.pack("<HBHH", 0x0000, head_type, flags, head_size)


def _rar4_main_header() -> bytes:
    body = struct.pack("<HI", 0, 0)  # HIGH_POS_AV, POS_AV
    return _rar4_common(0x73, 0x0000, 7 + len(body)) + body


def _rar4_file_header(name: str, data: bytes) -> bytes:
    name_b = name.encode("utf-8")
    fixed = struct.pack(
        "<IIBIIBBHI",
        len(data),  # PACK_SIZE
        len(data),  # UNP_SIZE
        0,  # HOST_OS
        0,  # FILE_CRC
        0,  # FTIME
        20,  # UNP_VER
        0x30,  # METHOD (store)
        len(name_b),  # NAME_SIZE
        0,  # ATTR
    )
    head_size = 7 + len(fixed) + len(name_b)
    return _rar4_common(0x74, 0x0000, head_size) + fixed + name_b + data


def _rar4_endarc() -> bytes:
    return _rar4_common(0x7B, 0x0000, 7)


def make_rar4_wellformed(path: str | Path) -> Path:
    """A hand-built RAR4 archive: marker + main header + two stored file
    headers (one nested, matching a plausible real-world layout) + end
    marker. No unrar/rarfile involved on either side."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    buf = bytearray(_RAR4_MAGIC)
    buf += _rar4_main_header()
    buf += _rar4_file_header("readme.txt", b"hello from a hand-built rar4 archive\n")
    buf += _rar4_file_header("data/values.csv", b"a,b,c\n1,2,3\n")
    buf += _rar4_endarc()
    p.write_bytes(bytes(buf))
    return p


def make_rar4_truncated(path: str | Path, keep_fraction: float = 0.6) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    buf = bytearray(_RAR4_MAGIC)
    buf += _rar4_main_header()
    buf += _rar4_file_header("alpha.txt", b"a" * 800)
    buf += _rar4_file_header("beta.txt", b"b" * 800)
    buf += _rar4_endarc()
    full = bytes(buf)
    p.write_bytes(full[: int(len(full) * keep_fraction)])
    return p


def make_rar4_magic_plus_random(path: str | Path, seed: int = 7, n: int = 2000) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    p.write_bytes(_RAR4_MAGIC + rng.randbytes(n))
    return p


# --------------------------------------------------------------------------
# rar5 -- hand-built vint-framed blocks
# --------------------------------------------------------------------------

_RAR5_MAGIC = b"Rar!\x1a\x07\x01\x00"


def _write_vint(value: int) -> bytes:
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _rar5_file_block(name: str, data: bytes) -> bytes:
    name_b = name.encode("utf-8")
    type_fields = (
        _write_vint(0)  # FileFlags
        + _write_vint(len(data))  # UnpackedSize
        + _write_vint(0)  # Attributes
        + _write_vint(0)  # CompressionInfo
        + _write_vint(0)  # HostOS
        + _write_vint(len(name_b))  # NameLength
        + name_b
    )
    header_flags = 0x0002  # data size present
    header_region = _write_vint(2) + _write_vint(header_flags) + _write_vint(len(data)) + type_fields
    header_size_field = _write_vint(len(header_region))
    crc = b"\x00\x00\x00\x00"
    return crc + header_size_field + header_region + data


def _rar5_endarc() -> bytes:
    header_region = _write_vint(5) + _write_vint(0)
    header_size_field = _write_vint(len(header_region))
    crc = b"\x00\x00\x00\x00"
    return crc + header_size_field + header_region


def make_rar5_wellformed(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    buf = bytearray(_RAR5_MAGIC)
    buf += _rar5_file_block("readme.txt", b"hello from a hand-built rar5 archive\n")
    buf += _rar5_file_block("data/values.csv", b"a,b,c\n1,2,3\n")
    buf += _rar5_endarc()
    p.write_bytes(bytes(buf))
    return p


def make_rar5_magic_plus_random(path: str | Path, seed: int = 9, n: int = 2000) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    p.write_bytes(_RAR5_MAGIC + rng.randbytes(n))
    return p
