"""Hand-built Apple/QuickTime MOV fixtures (iPhone / Live Photo layout).

iPhone layout: ``ftyp(qt  ), wide, mdat, moov`` with ``moov`` =
``mvhd`` (a real 108-byte box), ``meta`` (QuickTime flavour: ``hdlr`` +
``keys`` + ``ilst`` with 1-based indexed items), and ``trak``s.
"""

from __future__ import annotations

import struct
from datetime import datetime
from pathlib import Path

from ._video_fixtures import _MAC_EPOCH, _box, _tkhd, deterministic_random


def mvhd108(creation_dt: datetime, timescale: int = 600, duration: int = 1800) -> bytes:
    """A spec-sized (108-byte) version-0 ``mvhd`` box."""
    creation = int((creation_dt - _MAC_EPOCH).total_seconds())
    payload = struct.pack(">B3x", 0) + struct.pack(">IIII", creation, creation, timescale, duration)
    payload += b"\x00" * (100 - len(payload))
    box = _box(b"mvhd", payload)
    assert len(box) == 108
    return box


def _data_atom(value: str | int | float, indicator: int = 1) -> bytes:
    if isinstance(value, str):
        raw = value.encode("utf-8")
    elif isinstance(value, float):
        raw = struct.pack(">f", value)
        indicator = 23
    else:
        raw = struct.pack(">i", value)
        indicator = 21
    return _box(b"data", struct.pack(">II", indicator, 0) + raw)


def meta_atom(items: dict[str, str | int | float], *, iso_fullbox: bool = False) -> bytes:
    """QuickTime ``meta`` with an ``mdta`` keys table and matching ``ilst``."""
    hdlr = _box(b"hdlr", struct.pack(">B3x", 0) + b"\x00" * 4 + b"mdta" + b"\x00" * 12 + b"\x00")
    names = list(items)
    keys_payload = struct.pack(">B3xI", 0, len(names))
    for n in names:
        keys_payload += _box(b"mdta", n.encode("utf-8"))
    keys = _box(b"keys", keys_payload)
    ilst_payload = b""
    for i, n in enumerate(names, start=1):
        ilst_payload += struct.pack(">I", 8 + len(_data_atom(items[n]))) + struct.pack(">I", i) + _data_atom(items[n])
    ilst = _box(b"ilst", ilst_payload)
    body = hdlr + keys + ilst
    if iso_fullbox:
        body = b"\x00\x00\x00\x00" + body
    return _box(b"meta", body)


def video_trak(width: int = 1920, height: int = 1080) -> bytes:
    hdlr = _box(b"hdlr", struct.pack(">B3x", 0) + b"\x00" * 4 + b"vide" + b"\x00" * 12 + b"VideoHandle\x00")
    return _box(b"trak", _tkhd(width, height) + _box(b"mdia", hdlr))


APPLE_ITEMS = {
    "com.apple.quicktime.make": "Apple",
    "com.apple.quicktime.model": "iPhone 12 Pro",
    "com.apple.quicktime.software": "14.4",
    "com.apple.quicktime.creationdate": "2019-03-12T14:02:11-0700",
    "com.apple.quicktime.location.ISO6709": "+37.7749-122.4194+012.345/",
}
LIVE_ITEMS = {
    **APPLE_ITEMS,
    "com.apple.quicktime.content.identifier": "8F3A2C1E-5B7D-4E9A-9C21-0A1B2C3D4E5F",
    "com.apple.quicktime.still-image-time": -1,
}


def build_moov(items: dict[str, str | int | float] | None = None,
               creation_dt: datetime = datetime(2019, 3, 12, 21, 2, 11),
               *, iso_fullbox: bool = False) -> bytes:
    payload = mvhd108(creation_dt)
    if items is not None:
        payload += meta_atom(items, iso_fullbox=iso_fullbox)
    payload += video_trak()
    return _box(b"moov", payload)


def build_iphone_mov(items: dict[str, str | int | float] | None = None,
                     mdat_size: int = 4096, **kw) -> bytes:
    ftyp = _box(b"ftyp", b"qt  " + struct.pack(">I", 0) + b"qt  ")
    return ftyp + _box(b"wide", b"") + _box(b"mdat", b"\x00" * mdat_size) + build_moov(items, **kw)


def build_headless_mov(items: dict[str, str | int | float] | None = None,
                       junk: int = 8192, **kw) -> bytes:
    """Scrambled head (random bytes) followed by a surviving ``moov``."""
    return deterministic_random(junk, seed=99) + build_moov(items, **kw)


def write(path: str | Path, data: bytes) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p
