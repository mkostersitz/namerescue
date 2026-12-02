"""Video container extractor: mp4, mkv, avi, mov, wmv.

Video files are huge; this extractor never reads more than a head window
(first 8 MiB) plus a tail window (last 8 MiB) of the file -- 16 MiB total,
regardless of file size. All parsing works purely off those two in-memory
byte windows; no further seeks/reads happen once they are captured.

Container format is sniffed from content (magic bytes / box structure), not
from the file extension, since recovered files may carry the wrong
extension or none at all.

Strategies (see docs/extractors/video.md for details):

* mp4/mov -- walk top-level ISO-BMFF boxes in both windows (``moov`` may
  live at the head or, commonly, at the tail after a huge ``mdat``).
  ``moov/udta/(c)nam`` gives an authored title (High); ``mvhd`` creation
  time gives a camera-clip name (High); duration/size/codec always yield a
  Low technical descriptor. ``mdat`` with no reachable ``moov`` is treated
  as truncated/damaged.
  Apple/QuickTime ``moov/meta`` (``keys`` + ``ilst``) adds the iPhone
  model, local-time ``creationdate``, Live Photo marker/content identifier
  and GPS; when the file head is lost, ``moov`` is recovered by its strict
  ``moov``+``mvhd`` signature (``core/isobmff.py``).
* mkv -- EBML walk restricted to ``Segment > Info`` (Clusters, the bulk
  media data, are never descended into): ``Title``, ``DateUTC``,
  ``MuxingApp``.
* avi -- RIFF walk: ``LIST INFO`` chunk (``INAM``/``ICRD``/``ISFT``) and
  ``LIST hdrl`` (``avih`` header, ``strl/strh`` codec fourcc).
* wmv -- ASF object walk: Content Description Object (title/author) and
  File Properties Object (creation date/duration).

Every box/chunk/object walker bounds-checks every length field against the
in-memory window before touching it and stops cleanly on nonsense instead
of raising -- corrupt/hostile input is the normal case for this extractor.
"""

from __future__ import annotations

import re
import struct
from datetime import datetime, timedelta
from typing import BinaryIO

from ..core import isobmff
from ..core.plugin import BAND_HIGH, BAND_LOW, Evidence, Extractor, NameCandidate

_HEAD_CAP = 8 * 1024 * 1024
_TAIL_CAP = 8 * 1024 * 1024
_STEM_MAX = 96

_MAC_EPOCH = datetime(1904, 1, 1)
_EBML_DATE_EPOCH = datetime(2001, 1, 1)
_FILETIME_EPOCH = datetime(1601, 1, 1)

_EBML_MAGIC = b"\x1a\x45\xdf\xa3"
_ID_SEGMENT = 0x18538067
_ID_INFO = 0x1549A966
_ID_TITLE = 0x7BA9
_ID_DATE_UTC = 0x4461
_ID_MUXING_APP = 0x4D80
_ID_DURATION = 0x4489
_ID_TIMECODE_SCALE = 0x2AD7B1

_ASF_HEADER_GUID = bytes.fromhex("3026B2758E66CF11A6D900AA0062CE6C")
_ASF_CONTENT_DESC_GUID = bytes.fromhex("3326B2758E66CF11A6D900AA0062CE6C")
_ASF_FILE_PROPS_GUID = bytes.fromhex("A1DCAB8C47A9CF118EE400C00C205365")


# --------------------------------------------------------------------------
# Shared bounds-checked byte reader
# --------------------------------------------------------------------------


class _Reader:
    """A cursor over a bytes slice that returns ``None`` instead of raising
    once it runs past ``end`` -- every field read from a container header is
    "untrusted": bounds-check first, use second."""

    __slots__ = ("data", "pos", "end")

    def __init__(self, data: bytes, start: int = 0, end: int | None = None) -> None:
        self.data = data
        self.pos = start
        self.end = len(data) if end is None else end

    def read(self, n: int) -> bytes | None:
        if n < 0 or self.pos + n > self.end:
            return None
        chunk = self.data[self.pos : self.pos + n]
        self.pos += n
        return chunk

    def skip(self, n: int) -> bool:
        if n < 0 or self.pos + n > self.end:
            self.pos = self.end
            return False
        self.pos += n
        return True

    def u8(self) -> int | None:
        b = self.read(1)
        return b[0] if b is not None else None

    def u32(self) -> int | None:
        b = self.read(4)
        return int.from_bytes(b, "big") if b is not None else None

    def u64(self) -> int | None:
        b = self.read(8)
        return int.from_bytes(b, "big") if b is not None else None

    def u32_le(self) -> int | None:
        b = self.read(4)
        return int.from_bytes(b, "little") if b is not None else None


def _read_windows(fh: BinaryIO, size: int) -> tuple[bytes, bytes]:
    """Read at most ``_HEAD_CAP`` bytes from the start and, if the file is
    bigger than that, up to ``_TAIL_CAP`` more bytes from the end. Total
    bytes ever requested from ``fh.read`` is bounded by _HEAD_CAP +
    _TAIL_CAP regardless of ``size`` (even a bogus/stale ``size``)."""
    try:
        fh.seek(0)
        head = fh.read(_HEAD_CAP)
    except OSError:
        return b"", b""
    if size <= _HEAD_CAP or size <= len(head):
        return head, b""
    tail_start = max(_HEAD_CAP, size - _TAIL_CAP)
    try:
        fh.seek(tail_start)
        tail = fh.read(size - tail_start)
    except OSError:
        return head, b""
    return head, tail


def _format_descriptor(
    date_str: str | None,
    duration_s: float | None,
    width: int | None,
    height: int | None,
    codec: str | None,
) -> str:
    parts = ["video"]
    if date_str:
        parts.append(date_str)
    if duration_s is not None and duration_s >= 0:
        total = int(duration_s)
        minutes, seconds = divmod(total, 60)
        parts.append(f"{minutes}m{seconds:02d}s")
    if width and height:
        parts.append(f"{width}x{height}")
    if codec:
        parts.append(codec)
    return " ".join(parts)[:_STEM_MAX]


# --------------------------------------------------------------------------
# mp4 / mov (ISO-BMFF boxes)
# --------------------------------------------------------------------------


def _iter_boxes(data: bytes, max_boxes: int = 10_000):
    """Yield ``(fourcc, payload, complete)`` for top-level boxes in
    ``data``. ``complete`` is False when the declared box size overruns the
    window -- the caller should not trust that payload and should stop
    looking for siblings after it (we can no longer find them reliably)."""
    pos = 0
    n = len(data)
    count = 0
    while pos + 8 <= n and count < max_boxes:
        count += 1
        size = int.from_bytes(data[pos : pos + 4], "big")
        btype = data[pos + 4 : pos + 8].decode("latin-1")
        header = 8
        if size == 1:
            if pos + 16 > n:
                return
            size = int.from_bytes(data[pos + 8 : pos + 16], "big")
            header = 16
        if size != 0 and size < header:
            return  # nonsense length field
        end = n if size == 0 else pos + size
        complete = end <= n
        payload_end = min(end, n)
        yield btype, data[pos + header : payload_end], complete
        if size == 0 or not complete:
            return
        pos = end


def _find_first_box(data: bytes, box_type: str) -> tuple[bytes | None, bool]:
    for btype, payload, complete in _iter_boxes(data):
        if btype == box_type:
            return payload, complete
    return None, False


def _descend(data: bytes, *chain: str) -> bytes | None:
    cur = data
    for want in chain:
        nxt, complete = _find_first_box(cur, want)
        if nxt is None or not complete:
            return None
        cur = nxt
    return cur


def _mac_epoch_to_dt(seconds: int | None) -> datetime | None:
    if not seconds:  # 0 == unset per QuickTime/ISO-BMFF convention
        return None
    try:
        return _MAC_EPOCH + timedelta(seconds=seconds)
    except (OverflowError, OSError, ValueError):
        return None


def _parse_mvhd(payload: bytes) -> tuple[datetime | None, float | None]:
    r = _Reader(payload)
    version = r.u8()
    if version is None:
        return None, None
    r.skip(3)  # flags
    if version == 1:
        creation = r.u64()
        r.skip(8)  # modification_time
        timescale = r.u32()
        duration = r.u64()
    else:
        creation = r.u32()
        r.skip(4)
        timescale = r.u32()
        duration = r.u32()
    dt = _mac_epoch_to_dt(creation)
    if not timescale or duration is None:
        return dt, None
    return dt, duration / timescale


def _parse_tkhd(payload: bytes) -> tuple[int | None, int | None]:
    r = _Reader(payload)
    version = r.u8()
    if version is None:
        return None, None
    r.skip(3)  # flags
    if version == 1:
        r.skip(8 + 8 + 4 + 4 + 8)
    else:
        r.skip(4 + 4 + 4 + 4 + 4)
    r.skip(8)  # reserved
    r.skip(2 + 2 + 2 + 2)  # layer, alternate_group, volume, reserved
    r.skip(36)  # matrix
    width = r.u32()
    height = r.u32()
    if width is None or height is None:
        return None, None
    return width >> 16, height >> 16


def _parse_qt_string_atom(payload: bytes) -> str | None:
    r = _Reader(payload)
    length = r.u32()  # actually two u16 (length, language) read as one u32
    if length is None:
        return None
    length >>= 16  # top 16 bits are the string length
    text = r.read(length)
    if text is None:
        return None
    try:
        s = text.decode("utf-8")
    except UnicodeDecodeError:
        s = text.decode("latin-1", "replace")
    s = s.strip("\x00").strip()
    return s or None


def _parse_stsd_fourcc(stsd: bytes) -> str | None:
    r = _Reader(stsd)
    if r.u32() is None:  # version + flags
        return None
    if r.u32() is None:  # entry_count
        return None
    if r.u32() is None:  # first sample entry size
        return None
    fourcc = r.read(4)
    if fourcc is None:
        return None
    try:
        s = fourcc.decode("ascii")
    except UnicodeDecodeError:
        return None
    return s if s.isprintable() else None


def _find_moov_in_tail(tail: bytes) -> bytes | None:
    """Locate a top-level ``moov`` box inside the *tail* window.

    Unlike the head window (always byte 0 of the real file, so a
    sequential box walk from position 0 is valid), the tail window's first
    byte is an arbitrary offset near end-of-file that generally does *not*
    land on a box boundary -- sequential walking from "position 0" of the
    tail slice would just be parsing whatever random bytes happen to sit
    there. Instead, search for the literal ``moov`` fourcc and, for each
    occurrence, sanity-check the 4 bytes immediately before it as a
    plausible big-endian box-size field before trusting it."""
    n = len(tail)
    search_from = 0
    while True:
        idx = tail.find(b"moov", search_from)
        if idx == -1:
            return None
        if idx >= 4:
            box_start = idx - 4
            size = int.from_bytes(tail[box_start : box_start + 4], "big")
            if size >= 8:
                end = min(box_start + size, n)
                if end > box_start + 8:
                    return tail[box_start + 8 : end]
        search_from = idx + 1


_APPLE_KEY_PREFIX = "com.apple.quicktime."
_APPLE_YEAR_RANGE = (1995, 2100)
_CREATIONDATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})")
_ISO6709_RE = re.compile(r"^([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)")
_MAX_META_ITEMS = 256


def _decode_meta_value(type_indicator: int, raw: bytes) -> str | None:
    """Decode the value of a QuickTime metadata ``data`` atom."""
    if type_indicator == 1:  # UTF-8
        text = raw.decode("utf-8", "replace").strip("\x00").strip()
        return text or None
    if type_indicator in (21, 22) and 0 < len(raw) <= 8:  # signed / unsigned BE int
        return str(int.from_bytes(raw, "big", signed=(type_indicator == 21)))
    if type_indicator == 23 and len(raw) == 4:  # float32
        return f"{struct.unpack('>f', raw)[0]:g}"
    if type_indicator == 0 and raw:  # "implicit": keep only if clean text
        try:
            text = raw.decode("utf-8").strip("\x00").strip()
        except UnicodeDecodeError:
            return None
        return text if text.isprintable() and text else None
    return None


def _parse_apple_meta(meta: bytes) -> dict[str, str]:
    """Parse a QuickTime ``meta`` atom (``hdlr`` + ``keys`` + ``ilst``) into
    ``{key_name: value}``. Handles both the QuickTime layout (children start
    immediately) and the ISO layout (4-byte version/flags first). Tolerates
    truncation; never raises."""
    if len(meta) < 8:
        return {}
    body = meta if meta[4:8] == b"hdlr" else meta[4:]

    keys: list[str] = []
    ilst: bytes | None = None
    for btype, payload, _complete in _iter_boxes(body, max_boxes=64):
        if btype == "keys" and not keys:
            r = _Reader(payload)
            r.skip(4)  # version + flags
            count = r.u32() or 0
            for _ in range(min(count, _MAX_META_ITEMS)):
                size = r.u32()
                if size is None or size < 8:
                    break
                ns = r.read(4)
                name = r.read(size - 8)
                if ns is None or name is None:
                    break
                keys.append(name.decode("utf-8", "replace").strip("\x00"))
        elif btype == "ilst" and ilst is None:
            ilst = payload
    if not keys or ilst is None:
        return {}

    out: dict[str, str] = {}
    for item_id, item_payload, _c in _iter_boxes(ilst, max_boxes=_MAX_META_ITEMS):
        # Item "type" is the 1-based big-endian index into the keys table,
        # but _iter_boxes decoded it as latin-1 text.
        idx = int.from_bytes(item_id.encode("latin-1"), "big")
        if not 1 <= idx <= len(keys):
            continue
        for dtype, dpayload, dcomplete in _iter_boxes(item_payload, max_boxes=8):
            if dtype != "data" or len(dpayload) < 8:
                continue
            if not dcomplete:
                continue
            indicator = int.from_bytes(dpayload[0:4], "big") & 0xFFFFFF
            value = _decode_meta_value(indicator, dpayload[8:])
            if value is not None:
                out.setdefault(keys[idx - 1], value)
            break
    return out


def _apple_local_datetime(value: str | None) -> datetime | None:
    """``com.apple.quicktime.creationdate`` is local wall-clock time plus a
    UTC offset ("2019-03-12T14:02:11-0700"). Keep the wall-clock part: that
    is the time the person saw on their phone."""
    if not value:
        return None
    m = _CREATIONDATE_RE.match(value.strip())
    if not m:
        return None
    try:
        dt = datetime(*(int(g) for g in m.groups()))
    except ValueError:
        return None
    if not _APPLE_YEAR_RANGE[0] <= dt.year <= _APPLE_YEAR_RANGE[1]:
        return None
    return dt


def _apple_fields(meta: dict[str, str]) -> dict[str, str]:
    """Reduce the raw QuickTime key table to the handful of fields we use."""
    def get(name: str) -> str | None:
        return meta.get(_APPLE_KEY_PREFIX + name)

    out: dict[str, str] = {}
    for src, dst in (("make", "make"), ("model", "model"), ("software", "software")):
        v = get(src)
        if v:
            out[dst] = v
    cid = get("content.identifier")
    if cid:
        out["content_identifier"] = cid
        out["live_photo"] = "yes"
    elif get("live-photo-info") is not None or get("still-image-time") is not None:
        out["live_photo"] = "yes"
    loc = get("location.ISO6709")
    if loc:
        m = _ISO6709_RE.match(loc)
        if m:
            out["location"] = f"{float(m.group(1)):.5f},{float(m.group(2)):.5f}"
    return out


def _mp4_evidence(head: bytes, tail: bytes) -> Evidence:
    ev = Evidence()
    saw_ftyp = False
    saw_mdat = False
    moov_payload: bytes | None = None
    moov_by_signature = False

    for btype, payload, complete in _iter_boxes(head):
        if btype == "ftyp":
            saw_ftyp = True
        elif btype == "mdat":
            saw_mdat = True
        elif btype == "moov" and complete and moov_payload is None:
            moov_payload = payload

    if moov_payload is None and tail:
        moov_payload = _find_moov_in_tail(tail)

    if moov_payload is None and not saw_ftyp:
        # The file head is gone or scrambled (typical for recovered iPhone
        # MOVs) but the metadata atom may have survived: find it by its
        # strict signature rather than by walking boxes from byte 0.
        moov_payload = isobmff.find_moov(head) or (isobmff.find_moov(tail) if tail else None)
        moov_by_signature = moov_payload is not None

    if not saw_ftyp and not saw_mdat and moov_payload is None:
        return ev  # nothing recognizable at all

    title = muxer = None
    dt = duration_s = None
    width = height = None
    codec = None
    apple: dict[str, str] = {}
    apple_dt: datetime | None = None

    if moov_payload is not None:
        meta_payload, _ = _find_first_box(moov_payload, "meta")
        if meta_payload is not None:
            raw_meta = _parse_apple_meta(meta_payload)
            apple = _apple_fields(raw_meta)
            apple_dt = _apple_local_datetime(raw_meta.get(_APPLE_KEY_PREFIX + "creationdate"))

        mvhd_payload, _ = _find_first_box(moov_payload, "mvhd")
        if mvhd_payload is not None:
            dt, duration_s = _parse_mvhd(mvhd_payload)

        udta_payload, _ = _find_first_box(moov_payload, "udta")
        if udta_payload is not None:
            for btype, payload, complete in _iter_boxes(udta_payload):
                if not complete:
                    continue
                if btype == "\xa9nam":
                    title = _parse_qt_string_atom(payload)
                elif btype == "\xa9too":
                    muxer = _parse_qt_string_atom(payload)

        trak_payload, _ = _find_first_box(moov_payload, "trak")
        if trak_payload is not None:
            tkhd_payload, _ = _find_first_box(trak_payload, "tkhd")
            if tkhd_payload is not None:
                width, height = _parse_tkhd(tkhd_payload)
            stsd = _descend(trak_payload, "mdia", "minf", "stbl", "stsd")
            if stsd is not None:
                codec = _parse_stsd_fourcc(stsd)

    if title:
        ev.fields["title"] = title
        ev.candidates.append(
            NameCandidate(name=title[:_STEM_MAX], confidence=BAND_HIGH + 0.05, source="mp4-udta-title")
        )
    if apple_dt is not None:
        # Apple/QuickTime creation date is local wall-clock time, which is
        # what the person saw on their phone -- better than mvhd (UTC-ish).
        label = apple.get("model") or ("iPhone video" if apple.get("make") == "Apple" else "video")
        parts = [f"{apple_dt:%Y-%m-%d %H.%M.%S}", label]
        if apple.get("live_photo"):
            parts.append("Live Photo")
        ev.candidates.append(
            NameCandidate(
                name=" ".join(parts)[:_STEM_MAX],
                confidence=BAND_HIGH + 0.03,
                source="mov-apple-creationdate",
            )
        )
        ev.fields["date"] = apple_dt.strftime("%Y-%m-%d %H:%M:%S")
    elif not title and dt is not None:
        name = f"{dt:%Y-%m-%d %H.%M.%S} video"
        ev.candidates.append(
            NameCandidate(name=name, confidence=BAND_HIGH + 0.02, source="mp4-creation-time")
        )

    ev.fields.update(apple)

    if dt is not None and "date" not in ev.fields:
        ev.fields["date"] = dt.strftime("%Y-%m-%d %H:%M:%S")
    if duration_s is not None:
        ev.fields["duration_s"] = str(int(duration_s))
    if width and height:
        ev.fields["width"] = str(width)
        ev.fields["height"] = str(height)
    if codec:
        ev.fields["codec"] = codec
    if muxer:
        ev.fields["muxer"] = muxer

    date_str = dt.strftime("%Y-%m-%d") if dt is not None else None
    descriptor = _format_descriptor(date_str, duration_s, width, height, codec)
    ev.candidates.append(NameCandidate(name=descriptor, confidence=BAND_LOW + 0.1, source="mp4-descriptor"))

    if (saw_mdat and moov_payload is None) or moov_by_signature:
        ev.damaged = True  # no intact head, or metadata recovered by signature

    return ev


# --------------------------------------------------------------------------
# avi (RIFF)
# --------------------------------------------------------------------------


def _riff_iter(data: bytes, start: int, max_chunks: int = 10_000):
    pos = start
    n = len(data)
    count = 0
    while pos + 8 <= n and count < max_chunks:
        count += 1
        fourcc = data[pos : pos + 4]
        size = int.from_bytes(data[pos + 4 : pos + 8], "little")
        payload_start = pos + 8
        end = payload_start + size
        complete = end <= n
        payload_end = min(end, n)
        yield fourcc, data[payload_start:payload_end], complete
        if not complete:
            return
        pos = end + (end & 1)  # chunks are word-aligned


def _decode_riff_string(b: bytes) -> str | None:
    if not b:
        return None
    b = b.split(b"\x00", 1)[0]
    try:
        s = b.decode("utf-8")
    except UnicodeDecodeError:
        s = b.decode("latin-1", "replace")
    s = s.strip()
    return s or None


def _parse_avih(payload: bytes) -> tuple[int | None, int | None, float | None]:
    r = _Reader(payload)
    micro_sec_per_frame = r.u32_le()
    r.skip(4 + 4 + 4)  # max bytes/sec, padding granularity, flags
    total_frames = r.u32_le()
    r.skip(4 + 4 + 4)  # initial frames, streams, suggested buffer size
    width = r.u32_le()
    height = r.u32_le()
    duration_s = None
    if micro_sec_per_frame and total_frames:
        duration_s = (micro_sec_per_frame * total_frames) / 1_000_000
    return width, height, duration_s


def _parse_strl_codec(strl_payload: bytes) -> str | None:
    for fourcc, payload, complete in _riff_iter(strl_payload, 4):
        if fourcc == b"strh" and len(payload) >= 8:
            fcc_type = payload[0:4]
            fcc_handler = payload[4:8]
            if fcc_type == b"vids":
                try:
                    s = fcc_handler.decode("ascii")
                except UnicodeDecodeError:
                    return None
                s = s.strip("\x00 ")
                return s or None
        if not complete:
            break
    return None


def _avi_evidence(head: bytes) -> Evidence:
    ev = Evidence()
    if head[:4] != b"RIFF" or head[8:12] != b"AVI ":
        return ev

    title = date = software = None
    width = height = None
    duration_s = None
    codec = None

    for fourcc, payload, complete in _riff_iter(head, 12):
        if fourcc == b"LIST" and len(payload) >= 4:
            list_type = payload[:4]
            if list_type == b"INFO":
                for cfourcc, cpayload, ccomplete in _riff_iter(payload, 4):
                    if not ccomplete:
                        break
                    text = _decode_riff_string(cpayload)
                    if cfourcc == b"INAM":
                        title = text
                    elif cfourcc == b"ICRD":
                        date = text
                    elif cfourcc == b"ISFT":
                        software = text
            elif list_type == b"hdrl":
                for cfourcc, cpayload, ccomplete in _riff_iter(payload, 4):
                    if cfourcc == b"avih":
                        width, height, duration_s = _parse_avih(cpayload)
                    elif cfourcc == b"LIST" and len(cpayload) >= 4 and cpayload[:4] == b"strl":
                        codec = codec or _parse_strl_codec(cpayload)
                    if not ccomplete:
                        break
        if not complete:
            break

    if title:
        ev.fields["title"] = title
        ev.candidates.append(
            NameCandidate(name=title[:_STEM_MAX], confidence=BAND_HIGH + 0.05, source="avi-inam")
        )
    if date:
        ev.fields["date"] = date
    if software:
        ev.fields["muxer"] = software
    if width and height:
        ev.fields["width"] = str(width)
        ev.fields["height"] = str(height)
    if duration_s is not None:
        ev.fields["duration_s"] = str(int(duration_s))
    if codec:
        ev.fields["codec"] = codec

    descriptor = _format_descriptor(date, duration_s, width, height, codec)
    ev.candidates.append(NameCandidate(name=descriptor, confidence=BAND_LOW + 0.1, source="avi-descriptor"))
    return ev


# --------------------------------------------------------------------------
# mkv (EBML)
# --------------------------------------------------------------------------


def _ebml_read_id(data: bytes, pos: int, end: int) -> tuple[int, int] | None:
    if pos >= end:
        return None
    first = data[pos]
    if first == 0:
        return None
    length = 1
    mask = 0x80
    while mask and not (first & mask):
        mask >>= 1
        length += 1
    if length > 4 or pos + length > end:
        return None
    value = 0
    for i in range(length):
        value = (value << 8) | data[pos + i]
    return value, length


def _ebml_read_size(data: bytes, pos: int, end: int) -> tuple[int | None, int] | None:
    if pos >= end:
        return None
    first = data[pos]
    if first == 0:
        return None
    length = 1
    mask = 0x80
    while mask and not (first & mask):
        mask >>= 1
        length += 1
    if length > 8 or pos + length > end:
        return None
    value = first & (mask - 1)
    for i in range(1, length):
        value = (value << 8) | data[pos + i]
    if value == (1 << (7 * length)) - 1:
        return None, length  # "unknown size" marker
    return value, length


def _ebml_iter(data: bytes, start: int, end: int, max_elems: int = 10_000):
    pos = start
    count = 0
    while pos < end and count < max_elems:
        count += 1
        id_res = _ebml_read_id(data, pos, end)
        if id_res is None:
            return
        elem_id, id_len = id_res
        size_res = _ebml_read_size(data, pos + id_len, end)
        if size_res is None:
            return
        size, size_len = size_res
        payload_start = pos + id_len + size_len
        if payload_start > end:
            return
        if size is None:
            yield elem_id, data[payload_start:end], False
            return
        payload_end = payload_start + size
        complete = payload_end <= end
        yield elem_id, data[payload_start : min(payload_end, end)], complete
        if not complete:
            return
        pos = payload_end


def _decode_ebml_string(payload: bytes) -> str | None:
    if not payload:
        return None
    try:
        s = payload.decode("utf-8")
    except UnicodeDecodeError:
        s = payload.decode("latin-1", "replace")
    s = s.strip("\x00").strip()
    return s or None


def _decode_ebml_uint(payload: bytes) -> int | None:
    if not payload or len(payload) > 8:
        return None
    return int.from_bytes(payload, "big")


def _decode_ebml_date(payload: bytes) -> datetime | None:
    if not payload or len(payload) > 8:
        return None
    ns = int.from_bytes(payload, "big", signed=True)
    try:
        return _EBML_DATE_EPOCH + timedelta(microseconds=ns / 1000)
    except (OverflowError, OSError, ValueError):
        return None


def _decode_ebml_float(payload: bytes) -> float | None:
    if len(payload) == 4:
        return struct.unpack(">f", payload)[0]
    if len(payload) == 8:
        return struct.unpack(">d", payload)[0]
    return None


def _mkv_evidence(head: bytes) -> Evidence:
    ev = Evidence()
    n = len(head)

    segment_payload = None
    for elem_id, payload, _complete in _ebml_iter(head, 0, n):
        if elem_id == _ID_SEGMENT:
            segment_payload = payload
            break
    if not segment_payload:
        return ev

    info_payload = None
    for elem_id, payload, complete in _ebml_iter(segment_payload, 0, len(segment_payload)):
        if elem_id == _ID_INFO and complete:
            info_payload = payload
            break
        if not complete:
            break  # hit something (e.g. a huge Cluster) we can't see past
    if not info_payload:
        return ev

    title = muxing_app = None
    date_utc = None
    duration_val = None
    timecode_scale = 1_000_000
    for elem_id, payload, complete in _ebml_iter(info_payload, 0, len(info_payload)):
        if not complete:
            break
        if elem_id == _ID_TITLE:
            title = _decode_ebml_string(payload)
        elif elem_id == _ID_MUXING_APP:
            muxing_app = _decode_ebml_string(payload)
        elif elem_id == _ID_DATE_UTC:
            date_utc = _decode_ebml_date(payload)
        elif elem_id == _ID_DURATION:
            duration_val = _decode_ebml_float(payload)
        elif elem_id == _ID_TIMECODE_SCALE:
            scale = _decode_ebml_uint(payload)
            if scale:
                timecode_scale = scale

    if title:
        ev.fields["title"] = title
        ev.candidates.append(
            NameCandidate(name=title[:_STEM_MAX], confidence=BAND_HIGH + 0.05, source="mkv-title")
        )
    if muxing_app:
        ev.fields["muxer"] = muxing_app

    date_str = None
    if date_utc is not None:
        ev.fields["date"] = date_utc.strftime("%Y-%m-%d %H:%M:%S")
        date_str = date_utc.strftime("%Y-%m-%d")

    duration_s = None
    if duration_val is not None:
        duration_s = duration_val * timecode_scale / 1_000_000_000
        ev.fields["duration_s"] = str(int(duration_s))

    descriptor = _format_descriptor(date_str, duration_s, None, None, None)
    ev.candidates.append(NameCandidate(name=descriptor, confidence=BAND_LOW + 0.1, source="mkv-descriptor"))
    return ev


# --------------------------------------------------------------------------
# wmv (ASF)
# --------------------------------------------------------------------------


def _asf_iter(data: bytes, start: int, max_objs: int = 10_000):
    pos = start
    n = len(data)
    count = 0
    while pos + 24 <= n and count < max_objs:
        count += 1
        guid = data[pos : pos + 16]
        size = int.from_bytes(data[pos + 16 : pos + 24], "little")
        if size < 24:
            return
        payload_start = pos + 24
        end = payload_start + (size - 24)
        complete = end <= n
        yield guid, data[payload_start : min(end, n)], complete
        if not complete:
            return
        pos = end


def _decode_utf16(b: bytes | None) -> str | None:
    if not b:
        return None
    try:
        s = b.decode("utf-16-le", "replace")
    except (UnicodeDecodeError, LookupError):
        return None
    s = s.rstrip("\x00").strip()
    return s or None


def _parse_asf_content_desc(payload: bytes) -> tuple[str | None, str | None]:
    if len(payload) < 10:
        return None, None
    title_len = int.from_bytes(payload[0:2], "little")
    author_len = int.from_bytes(payload[2:4], "little")
    offset = 10
    title_b = payload[offset : offset + title_len]
    offset += title_len
    author_b = payload[offset : offset + author_len]
    if len(payload) < offset + author_len:
        return None, None
    return _decode_utf16(title_b), _decode_utf16(author_b)


def _filetime_to_dt(ft: int) -> datetime | None:
    if not ft:
        return None
    try:
        return _FILETIME_EPOCH + timedelta(microseconds=ft / 10)
    except (OverflowError, OSError, ValueError):
        return None


def _parse_asf_file_props(payload: bytes) -> tuple[datetime | None, float | None]:
    if len(payload) < 48:
        return None, None
    creation_ft = int.from_bytes(payload[24:32], "little")
    play_duration_100ns = int.from_bytes(payload[40:48], "little")
    dt = _filetime_to_dt(creation_ft)
    duration_s = play_duration_100ns / 10_000_000 if play_duration_100ns else None
    return dt, duration_s


def _wmv_evidence(head: bytes) -> Evidence:
    ev = Evidence()
    if len(head) < 30 or head[:16] != _ASF_HEADER_GUID:
        return ev

    title = None
    dt = duration_s = None
    for guid, payload, _complete in _asf_iter(head, 30):
        if guid == _ASF_CONTENT_DESC_GUID and title is None:
            title, _author = _parse_asf_content_desc(payload)
        elif guid == _ASF_FILE_PROPS_GUID and dt is None:
            dt, duration_s = _parse_asf_file_props(payload)

    if title:
        ev.fields["title"] = title
        ev.candidates.append(
            NameCandidate(name=title[:_STEM_MAX], confidence=BAND_HIGH + 0.05, source="asf-title")
        )

    date_str = None
    if dt is not None:
        ev.fields["date"] = dt.strftime("%Y-%m-%d %H:%M:%S")
        date_str = dt.strftime("%Y-%m-%d")
    if duration_s is not None:
        ev.fields["duration_s"] = str(int(duration_s))

    descriptor = _format_descriptor(date_str, duration_s, None, None, None)
    ev.candidates.append(NameCandidate(name=descriptor, confidence=BAND_LOW + 0.1, source="asf-descriptor"))
    return ev


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------


class VideoExtractor(Extractor):
    """mp4 / mkv / avi / mov / wmv. Read cap: head 8 MiB + tail 8 MiB."""

    types = {"mp4", "mkv", "avi", "mov", "wmv"}

    def extract(self, path: str, size: int) -> Evidence:
        try:
            return self._extract(path, size)
        except Exception:  # noqa: BLE001 - contract: extract() must never raise
            return Evidence()

    def _extract(self, path: str, size: int) -> Evidence:
        try:
            with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
                head, tail = _read_windows(fh, size)
        except OSError:
            return Evidence()
        if not head and not tail:
            return Evidence()

        if head[:4] == b"RIFF" and head[8:12] == b"AVI ":
            return _avi_evidence(head)
        if head[:4] == _EBML_MAGIC:
            return _mkv_evidence(head)
        if head[:16] == _ASF_HEADER_GUID:
            return _wmv_evidence(head)
        return _mp4_evidence(head, tail)


EXTRACTOR = VideoExtractor()
