"""Hand-built, minimal video-container fixtures for test_video.py only.

Private to this WP (leading underscore -> the extractor registry's
auto-discovery in namerescue.core.registry also skips underscore-prefixed
modules, though that is irrelevant here since this lives under tests/, not
namerescue/extractors/).

Everything here is store-only bytes assembled from stdlib primitives: no
real media, nothing copyrighted, nothing that depends on ``namerescue`` (an
independent ground truth, mirroring the philosophy of
tests/fixtures/make_fixtures.py). Byte layouts are re-derived here rather
than imported from namerescue.extractors.video, on purpose.

Large fixtures (the read-cap sparse file, the moov-in-tail-window file) are
built with seek + write so no more than a few KB is ever held in memory or
written densely to disk, and are always written under a pytest tmp_path
(never committed).
"""

from __future__ import annotations

import random
import struct
from datetime import datetime
from pathlib import Path

_MAC_EPOCH = datetime(1904, 1, 1)
_FILETIME_EPOCH = datetime(1601, 1, 1)

_EBML_MAGIC = b"\x1a\x45\xdf\xa3"
_ASF_HEADER_GUID = bytes.fromhex("3026B2758E66CF11A6D900AA0062CE6C")
_ASF_CONTENT_DESC_GUID = bytes.fromhex("3326B2758E66CF11A6D900AA0062CE6C")
_ASF_FILE_PROPS_GUID = bytes.fromhex("A1DCAB8C47A9CF118EE400C00C205365")


def deterministic_random(n: int, seed: int = 1234) -> bytes:
    """``n`` reproducible pseudo-random bytes."""
    return bytes(random.Random(seed).randbytes(n)) if n > 0 else b""


# --------------------------------------------------------------------------
# mp4 / mov (ISO-BMFF)
# --------------------------------------------------------------------------


def _box(btype: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + btype + payload


def _qt_string_atom(fourcc: bytes, text: str, lang: int = 0) -> bytes:
    data = text.encode("utf-8")
    return _box(fourcc, struct.pack(">HH", len(data), lang) + data)


def _ftyp(brand: bytes = b"isom") -> bytes:
    payload = brand + struct.pack(">I", 512) + b"isomiso2avc1mp41"
    return _box(b"ftyp", payload)


def _mvhd(creation_dt: datetime, timescale: int = 600, duration: int = 0) -> bytes:
    creation = int((creation_dt - _MAC_EPOCH).total_seconds())
    payload = struct.pack(">B3x", 0) + struct.pack(">IIII", creation, creation, timescale, duration)
    return _box(b"mvhd", payload)


def _tkhd(width: int, height: int) -> bytes:
    payload = struct.pack(">B3x", 0)
    payload += b"\x00" * 20  # creation, modification, track_id, reserved, duration
    payload += b"\x00" * 8  # reserved
    payload += b"\x00" * 8  # layer, alternate_group, volume, reserved
    payload += b"\x00" * 36  # unity matrix placeholder (value irrelevant to parser)
    payload += struct.pack(">II", width << 16, height << 16)
    return _box(b"tkhd", payload)


def _udta(title: str | None = None, encoder: str | None = None) -> bytes:
    payload = b""
    if title is not None:
        payload += _qt_string_atom(b"\xa9nam", title)
    if encoder is not None:
        payload += _qt_string_atom(b"\xa9too", encoder)
    return _box(b"udta", payload)


def _moov(
    creation_dt: datetime | None = None,
    title: str | None = None,
    width: int | None = None,
    height: int | None = None,
    timescale: int = 600,
    duration: int = 0,
) -> bytes:
    payload = b""
    if creation_dt is not None:
        payload += _mvhd(creation_dt, timescale=timescale, duration=duration)
    if width and height:
        payload += _box(b"trak", _tkhd(width, height))
    if title is not None:
        payload += _udta(title=title)
    return _box(b"moov", payload)


def build_mp4_with_title_bytes(
    title: str | None = "Vacation Clip",
    creation_dt: datetime = datetime(2019, 6, 2, 12, 34, 56),
    width: int = 1920,
    height: int = 1080,
    duration_s: int = 754,
    mdat_size: int = 256,
) -> bytes:
    ftyp = _ftyp()
    moov = _moov(
        creation_dt=creation_dt,
        title=title,
        width=width,
        height=height,
        timescale=600,
        duration=duration_s * 600,
    )
    mdat = _box(b"mdat", b"\x00" * mdat_size)
    return ftyp + moov + mdat


def make_mp4_with_title(path: str | Path, **kwargs) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(build_mp4_with_title_bytes(**kwargs))
    return p


def build_mp4_no_moov_bytes(mdat_size: int = 4096) -> bytes:
    """ftyp + mdat only -- as if a trailing moov was cut off by recovery."""
    return _ftyp() + _box(b"mdat", b"\x00" * mdat_size)


def make_mp4_no_moov(path: str | Path, **kwargs) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(build_mp4_no_moov_bytes(**kwargs))
    return p


def make_mp4_moov_in_tail(
    path: str | Path,
    total_size: int = 20 * 1024 * 1024,
    title: str = "Tail Title",
) -> Path:
    """A file bigger than head+tail cap (16 MiB) with ``moov`` placed so it
    only falls inside the *tail* 8 MiB window -- exercises the "moov may be
    at head OR tail" requirement. Written with seek+write so the large
    middle region is never held in memory (and is left as filesystem-filled
    zero bytes rather than densely written)."""
    ftyp = _ftyp()
    moov = _moov(title=title)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    mdat_header_size = 8
    mdat_payload_size = total_size - len(ftyp) - mdat_header_size - len(moov)
    mdat_header = struct.pack(">I", mdat_header_size + mdat_payload_size) + b"mdat"
    with open(p, "wb") as fh:
        fh.write(ftyp)
        fh.write(mdat_header)
        fh.seek(total_size - len(moov))
        fh.write(moov)
    return p


def make_mp4_huge_sparse(path: str | Path, total_size: int = 100 * 1024 * 1024) -> Path:
    """A large file with a valid ``ftyp`` at the head and nothing else
    meaningful -- used only to assert the extractor's read cap, written
    with seek+write so the bulk of it is never materialized."""
    ftyp = _ftyp()
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "wb") as fh:
        fh.write(ftyp)
        fh.seek(total_size - 1)
        fh.write(b"\x00")
    return p


# --------------------------------------------------------------------------
# avi (RIFF)
# --------------------------------------------------------------------------


def _riff_chunk(fourcc: bytes, payload: bytes) -> bytes:
    padded = payload + (b"\x00" if len(payload) % 2 else b"")
    return fourcc + struct.pack("<I", len(payload)) + padded


def _riff_list(list_type: bytes, children: bytes) -> bytes:
    return _riff_chunk(b"LIST", list_type + children)


def _avih(width: int = 1920, height: int = 1080, fps: int = 30, frames: int = 300) -> bytes:
    micro_sec_per_frame = int(1_000_000 / fps)
    payload = struct.pack(
        "<10I", micro_sec_per_frame, 0, 0, 0, frames, 0, 1, 0, width, height
    )
    payload += b"\x00" * 16  # dwReserved[4]
    return payload


def build_avi_with_info_bytes(
    title: str = "Birthday Party",
    date: str = "Sat Jun 01 12:00:00 2019",
    software: str = "VirtualDub",
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
    frames: int = 300,
    movi_payload_size: int = 512,
) -> bytes:
    hdrl = _riff_list(b"hdrl", _riff_chunk(b"avih", _avih(width, height, fps, frames)))
    info_children = _riff_chunk(b"INAM", title.encode("utf-8") + b"\x00")
    info_children += _riff_chunk(b"ICRD", date.encode("utf-8") + b"\x00")
    info_children += _riff_chunk(b"ISFT", software.encode("utf-8") + b"\x00")
    info = _riff_list(b"INFO", info_children)
    movi = _riff_list(b"movi", b"\x00" * movi_payload_size)
    body = hdrl + info + movi
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"AVI " + body


def make_avi_with_info(path: str | Path, **kwargs) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(build_avi_with_info_bytes(**kwargs))
    return p


# --------------------------------------------------------------------------
# mkv (EBML)
# --------------------------------------------------------------------------


def _ebml_elem(elem_id: int, id_len: int, payload: bytes, size_len: int = 4) -> bytes:
    id_b = elem_id.to_bytes(id_len, "big")
    marker = 1 << (7 * size_len)
    size_b = (len(payload) | marker).to_bytes(size_len, "big")
    return id_b + size_b + payload


def _ebml_string(elem_id: int, id_len: int, text: str) -> bytes:
    return _ebml_elem(elem_id, id_len, text.encode("utf-8"))


def _ebml_date(elem_id: int, id_len: int, dt: datetime) -> bytes:
    ns = int((dt - datetime(2001, 1, 1)).total_seconds() * 1_000_000_000)
    return _ebml_elem(elem_id, id_len, ns.to_bytes(8, "big", signed=True))


def build_mkv_with_title_bytes(
    title: str = "Family Reunion",
    date_utc: datetime = datetime(2020, 5, 1, 10, 0, 0),
    muxing_app: str = "libmatroska-0.0",
) -> bytes:
    info_children = _ebml_string(0x7BA9, 2, title)  # Title
    info_children += _ebml_date(0x4461, 2, date_utc)  # DateUTC
    info_children += _ebml_string(0x4D80, 2, muxing_app)  # MuxingApp
    info = _ebml_elem(0x1549A966, 4, info_children)  # Info
    segment_payload = info
    segment = _ebml_elem(0x18538067, 4, segment_payload)  # Segment
    ebml_header = _ebml_elem(0x1A45DFA3, 4, b"\x01\x00\x00\x00")  # EBML header (minimal)
    return ebml_header + segment


def make_mkv_with_title(path: str | Path, **kwargs) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(build_mkv_with_title_bytes(**kwargs))
    return p


# --------------------------------------------------------------------------
# wmv (ASF)
# --------------------------------------------------------------------------


def _asf_object(guid: bytes, payload: bytes) -> bytes:
    return guid + struct.pack("<Q", 24 + len(payload)) + payload


def _asf_content_desc(title: str, author: str = "") -> bytes:
    title_b = title.encode("utf-16-le") + b"\x00\x00"
    author_b = (author.encode("utf-16-le") + b"\x00\x00") if author else b""
    header = struct.pack("<HHHHH", len(title_b), len(author_b), 0, 0, 0)
    return _asf_object(_ASF_CONTENT_DESC_GUID, header + title_b + author_b)


def _asf_file_props(creation_dt: datetime, duration_s: float) -> bytes:
    filetime = int((creation_dt - _FILETIME_EPOCH).total_seconds() * 10_000_000)
    play_duration = int(duration_s * 10_000_000)
    payload = (
        b"\x00" * 16  # FileID
        + struct.pack("<Q", 0)  # FileSize
        + struct.pack("<Q", filetime)  # CreationDate
        + struct.pack("<Q", 0)  # DataPacketsCount
        + struct.pack("<Q", play_duration)  # PlayDuration
    )
    return _asf_object(_ASF_FILE_PROPS_GUID, payload)


def build_wmv_with_title_bytes(
    title: str = "Home Movie",
    author: str = "Recovered Author",
    creation_dt: datetime = datetime(2015, 3, 10, 9, 0, 0),
    duration_s: float = 120.0,
) -> bytes:
    objects = _asf_content_desc(title, author) + _asf_file_props(creation_dt, duration_s)
    num_objects = 2
    header_size = 30 + len(objects)
    header = (
        _ASF_HEADER_GUID
        + struct.pack("<Q", header_size)
        + struct.pack("<I", num_objects)
        + b"\x00\x00"
        + objects
    )
    return header


def make_wmv_with_title(path: str | Path, **kwargs) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(build_wmv_with_title_bytes(**kwargs))
    return p


# --------------------------------------------------------------------------
# "correct magic, then garbage" fixtures (per-container)
# --------------------------------------------------------------------------

_MAGIC_PREFIXES = {
    "mp4": lambda: _ftyp(),
    "avi": lambda: b"RIFF" + struct.pack("<I", 0x7FFFFFFF) + b"AVI ",
    "mkv": lambda: _EBML_MAGIC,
    "wmv": lambda: _ASF_HEADER_GUID + struct.pack("<Q", 0x7FFFFFFF) + struct.pack("<I", 1) + b"\x00\x00",
}


def make_magic_plus_random(path: str | Path, kind: str, n_random: int = 4096, seed: int = 1) -> Path:
    """Correct container signature followed by deterministic random bytes."""
    prefix = _MAGIC_PREFIXES[kind]()
    data = prefix + deterministic_random(n_random, seed=seed)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p
