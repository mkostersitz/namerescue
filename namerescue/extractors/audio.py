"""Extractor: audio (mp3, flac, m4a, ogg, wav, wma).

Evidence sources, best first:

1. **Authored tags** (High) via ``mutagen``: ID3v2 (mp3), Vorbis comments
   (flac/ogg), MP4 atoms (m4a), ASF attributes (wma), an embedded ``id3 ``
   RIFF chunk or the classic ``LIST/INFO`` chunk (wav).
2. **ID3v1 tail salvage** (High, ``damaged=True``): mp3 only. Works even
   when the ID3v2 head is destroyed -- either because mutagen's own loader
   silently falls back to the v1 tag internally (we detect that by checking
   whether a literal ``ID3`` signature still exists at offset 0), or, when
   the whole-file open raises outright, via an explicit bounded re-parse.
3. **Descriptor fallback** (Low): duration + bitrate from stream info,
   e.g. ``"audio 03m41s 320kbps"``. Evidence fields are populated even when
   no candidate is produced.

Read caps: mutagen's normal ``File()`` open on a well-formed file seeks
within it rather than slurping it whole, so that path is unbounded only in
the sense mutagen itself bounds it. When that open raises (corrupt/damaged
input -- the normal case here) every fallback below it is capped: a head
read of ``_HEAD_CAP`` (1 MB) for a re-parse of a possibly-truncated ID3v2
tag or a RIFF ``LIST/INFO`` chunk, and a tail read of ``_TAIL_CAP``
(128 KB) for an ID3v1 trailer.
"""

from __future__ import annotations

import io
import re

import mutagen
from mutagen.asf import ASF
from mutagen.id3 import ID3
from mutagen.mp3 import MP3

from ..core.plugin import BAND_LOW, BAND_MEDIUM, Evidence, Extractor, NameCandidate

_HEAD_CAP = 1024 * 1024
_TAIL_CAP = 128 * 1024
_ID3V1_SIZE = 128

_TRACK_JUNK_RE = re.compile(r"^track\s*\d+$", re.IGNORECASE)
_AUDIOTRACK_JUNK_RE = re.compile(r"^audiotrack\s*\d+$", re.IGNORECASE)
_UNKNOWN_JUNK_RE = re.compile(r"^unknown\s+(artist|album)$", re.IGNORECASE)

# mutagen "easy"-style dict tags (EasyID3, EasyMP4, native Vorbis comments
# for flac/ogg) all key on these lowercase names.
_EASY_FIELD_MAP = {
    "title": "title",
    "artist": "artist",
    "albumartist": "albumartist",
    "album": "album",
    "track": "tracknumber",
    "disc": "discnumber",
    "date": "date",
}

# Raw ID3 frame ids (mp3 opened without "easy", and wav's embedded id3 chunk).
_ID3_FRAME_MAP = {
    "title": "TIT2",
    "artist": "TPE1",
    "albumartist": "TPE2",
    "album": "TALB",
    "track": "TRCK",
    "disc": "TPOS",
}
_ID3_DATE_FRAMES = ("TDRC", "TYER", "TDAT")

# WMA/ASF standard attribute names (Windows Media convention).
_ASF_FIELD_MAP = {
    "title": "Title",
    "artist": "Author",
    "albumartist": "WM/AlbumArtist",
    "album": "WM/AlbumTitle",
    "track": "WM/TrackNumber",
    "disc": "WM/PartOfSet",
    "date": "WM/Year",
}

# Classic RIFF LIST/INFO subchunk ids mutagen's WAVE class does not read
# (it only understands an embedded "id3 " chunk).
_RIFF_INFO_MAP = {
    b"INAM": "title",
    b"IART": "artist",
    b"IPRD": "album",
    b"ICRD": "date",
}


def _is_junk_text(value: str) -> bool:
    v = value.strip()
    if not v:
        return True
    if v.isdigit():
        return True
    if _TRACK_JUNK_RE.match(v) or _AUDIOTRACK_JUNK_RE.match(v) or _UNKNOWN_JUNK_RE.match(v):
        return True
    return False


def _clean_or_none(raw: str | None) -> str | None:
    if not raw:
        return None
    v = raw.strip()
    return None if _is_junk_text(v) else v


def _norm_num(raw: str | None) -> int | None:
    """``"3/12"`` -> ``3``; ``"03"`` -> ``3``; junk/missing -> ``None``."""
    if not raw:
        return None
    first = raw.split("/", 1)[0].strip()
    m = re.match(r"\d+", first)
    if not m:
        return None
    try:
        return int(m.group())
    except ValueError:
        return None


def _norm_year(raw: str | None) -> str | None:
    if not raw:
        return None
    m = re.search(r"(\d{4})", raw)
    return m.group(1) if m else None


def _from_easy_dict(tags) -> dict[str, str]:
    out: dict[str, str] = {}
    for field, key in _EASY_FIELD_MAP.items():
        try:
            val = tags.get(key)
        except Exception:
            val = None
        if val:
            text = str(val[0]).strip()
            if text:
                out[field] = text
    return out


def _from_id3_frames(tags) -> dict[str, str]:
    out: dict[str, str] = {}
    for field, frame_id in _ID3_FRAME_MAP.items():
        try:
            frame = tags.get(frame_id)
            text = getattr(frame, "text", None) if frame is not None else None
        except Exception:
            text = None
        if text:
            val = str(text[0]).strip()
            if val:
                out[field] = val
    for frame_id in _ID3_DATE_FRAMES:
        try:
            frame = tags.get(frame_id)
            text = getattr(frame, "text", None) if frame is not None else None
        except Exception:
            text = None
        if text:
            val = str(text[0]).strip()
            if val:
                out["date"] = val
                break
    return out


def _from_asf(tags) -> dict[str, str]:
    out: dict[str, str] = {}
    for field, key in _ASF_FIELD_MAP.items():
        try:
            val = tags.get(key)
        except Exception:
            val = None
        if val:
            item = val[0]
            text = str(getattr(item, "value", item)).strip()
            if text:
                out[field] = text
    return out


def _safe_read_tags(mf) -> dict[str, str]:
    tags = getattr(mf, "tags", None)
    if tags is None:
        return {}
    try:
        if isinstance(mf, ASF):
            return _from_asf(tags)
        if hasattr(tags, "getall"):
            return _from_id3_frames(tags)
        return _from_easy_dict(tags)
    except Exception:  # noqa: BLE001 - any tag-shape surprise degrades to "no tags"
        return {}


def _has_id3v2_signature(path: str) -> bool:
    try:
        with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
            head = fh.read(3)
    except OSError:
        return False
    return head == b"ID3"


def _parse_id3v1(tail: bytes) -> dict[str, str]:
    if len(tail) < _ID3V1_SIZE:
        return {}
    block = tail[-_ID3V1_SIZE:]
    if block[:3] != b"TAG":
        return {}

    def field(start: int, end: int) -> str:
        return block[start:end].split(b"\x00", 1)[0].decode("latin-1", "replace").strip()

    out: dict[str, str] = {}
    title = field(3, 33)
    artist = field(33, 63)
    album = field(63, 93)
    year = field(93, 97)
    if title:
        out["title"] = title
    if artist:
        out["artist"] = artist
    if album:
        out["album"] = album
    if year.isdigit():
        out["date"] = year
    # ID3v1.1: a zero byte at 125 followed by a nonzero track byte at 126.
    if block[125] == 0 and block[126] != 0:
        out["track"] = str(block[126])
    return out


def _salvage_id3(path: str, size: int) -> tuple[dict[str, str], bool]:
    """Bounded, mp3-oriented salvage: head-only ID3v2 re-parse + v1 tail.

    Returns ``(raw_fields, damaged)``. ``damaged`` is True whenever this
    path actually found something (finding tags this way already implies
    the file needed non-standard recovery).
    """
    raw: dict[str, str] = {}
    damaged = False

    try:
        with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
            head = fh.read(_HEAD_CAP)
    except OSError:
        head = b""
    if head:
        try:
            id3 = ID3(fileobj=io.BytesIO(head))
            found = _from_id3_frames(id3)
            if found:
                raw.update(found)
                damaged = True
        except Exception:  # noqa: BLE001 - corrupt input is the normal case
            pass

    try:
        with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
            fh.seek(max(0, size - _TAIL_CAP))
            tail = fh.read()
    except OSError:
        tail = b""
    v1 = _parse_id3v1(tail)
    if v1:
        for k, v in v1.items():
            raw.setdefault(k, v)
        damaged = True

    return raw, damaged


def _riff_info_tags(path: str) -> dict[str, str]:
    """Manual scan for a classic RIFF ``LIST/INFO`` chunk.

    mutagen's ``WAVE`` class only reads an embedded ``id3 `` chunk, not the
    older ``INFO``/``INAM`` convention -- this fills that gap. Bounded to a
    ``_HEAD_CAP`` head read and a fixed iteration budget so hostile chunk
    sizes cannot spin the parser.
    """
    try:
        with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
            head = fh.read(_HEAD_CAP)
    except OSError:
        return {}
    if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        return {}

    out: dict[str, str] = {}
    n = len(head)
    pos = 12
    steps = 0
    while pos + 8 <= n and steps < 1000:
        steps += 1
        chunk_id = head[pos : pos + 4]
        size = int.from_bytes(head[pos + 4 : pos + 8], "little")
        if size < 0 or size > n:
            break
        body_start = pos + 8
        body_end = body_start + size
        if chunk_id == b"LIST" and body_start + 4 <= n and head[body_start : body_start + 4] == b"INFO":
            sub_pos = body_start + 4
            sub_end = min(body_end, n)
            sub_steps = 0
            while sub_pos + 8 <= sub_end and sub_steps < 200:
                sub_steps += 1
                sub_id = head[sub_pos : sub_pos + 4]
                sub_size = int.from_bytes(head[sub_pos + 4 : sub_pos + 8], "little")
                if sub_size < 0:
                    break
                data_start = sub_pos + 8
                data_end = data_start + sub_size
                if data_end > n:
                    break
                field = _RIFF_INFO_MAP.get(sub_id)
                if field:
                    text = head[data_start:data_end].split(b"\x00", 1)[0].decode(
                        "latin-1", "replace"
                    ).strip()
                    if text:
                        out.setdefault(field, text)
                sub_pos = data_end + (sub_size & 1)  # chunks are word-aligned
            break  # only the first INFO list matters
        pos = body_end + (size & 1)
    return out


def _build_candidates(raw: dict[str, str]) -> list[NameCandidate]:
    artist = _clean_or_none(raw.get("artist")) or _clean_or_none(raw.get("albumartist"))
    album = _clean_or_none(raw.get("album"))
    title = _clean_or_none(raw.get("title"))
    track_num = _norm_num(raw.get("track"))

    out: list[NameCandidate] = []
    if artist and album and title and track_num is not None:
        name = f"{artist} - {album} - {track_num:02d} - {title}"
        out.append(NameCandidate(name=name, confidence=0.95, source="tags-artist-album-track-title"))
    if artist and title:
        out.append(NameCandidate(name=f"{artist} - {title}", confidence=0.88, source="tags-artist-title"))
    if title:
        out.append(
            NameCandidate(name=title, confidence=round(BAND_MEDIUM + 0.1, 3), source="tags-title")
        )
    return out


def _build_fields(raw: dict[str, str], info) -> dict[str, str]:
    fields: dict[str, str] = {}
    artist = raw.get("artist") or raw.get("albumartist")
    if artist and artist.strip():
        fields["artist"] = artist.strip()
    if raw.get("album", "").strip():
        fields["album"] = raw["album"].strip()
    if raw.get("title", "").strip():
        fields["title"] = raw["title"].strip()
    track_num = _norm_num(raw.get("track"))
    if track_num is not None:
        fields["track"] = str(track_num)
    disc_num = _norm_num(raw.get("disc"))
    if disc_num is not None:
        fields["disc"] = str(disc_num)
    year = _norm_year(raw.get("date"))
    if year:
        fields["year"] = year

    if info is not None:
        length = getattr(info, "length", None)
        if length:
            fields["duration_s"] = str(round(length))
        bitrate = getattr(info, "bitrate", None)
        if bitrate:
            fields["bitrate"] = str(round(bitrate / 1000))  # kbps
    return fields


def _build_descriptor_candidate(info) -> NameCandidate | None:
    if info is None:
        return None
    length = getattr(info, "length", None)
    bitrate = getattr(info, "bitrate", None)
    parts = ["audio"]
    if length:
        total = int(round(length))
        mm, ss = divmod(total, 60)
        parts.append(f"{mm:02d}m{ss:02d}s")
    if bitrate:
        parts.append(f"{round(bitrate / 1000)}kbps")
    if len(parts) == 1:
        return None
    return NameCandidate(
        name=" ".join(parts), confidence=round(BAND_LOW + 0.05, 3), source="audio-descriptor"
    )


class AudioExtractor(Extractor):
    types = {"mp3", "flac", "m4a", "ogg", "wav", "wma"}

    def extract(self, path: str, size: int) -> Evidence:
        try:
            return self._extract(path, size)
        except Exception:  # noqa: BLE001 - contractually must never raise
            return Evidence()

    def _extract(self, path: str, size: int) -> Evidence:
        ev = Evidence()
        if size <= 0:
            return ev

        try:
            mf = mutagen.File(path, easy=True)
        except Exception:  # noqa: BLE001 - corrupt input is the normal case
            mf = None

        raw: dict[str, str] = {}
        info = None
        damaged = False

        if mf is not None:
            info = getattr(mf, "info", None)
            raw = _safe_read_tags(mf)
            if raw and isinstance(mf, MP3) and not _has_id3v2_signature(path):
                # Tags only exist because mutagen (or our own salvage below)
                # fell back to the ID3v1 trailer -- the ID3v2 head is gone.
                damaged = True

        if mf is None or not raw:
            salvage_raw, salvage_damaged = _salvage_id3(path, size)
            for k, v in salvage_raw.items():
                raw.setdefault(k, v)
            if salvage_raw:
                damaged = damaged or salvage_damaged

        if not raw:
            riff_raw = _riff_info_tags(path)
            for k, v in riff_raw.items():
                raw.setdefault(k, v)

        ev.fields.update(_build_fields(raw, info))
        ev.candidates.extend(_build_candidates(raw))
        descriptor = _build_descriptor_candidate(info)
        if descriptor is not None:
            ev.candidates.append(descriptor)
        ev.damaged = damaged
        return ev


EXTRACTOR = AudioExtractor()
