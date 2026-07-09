"""Extractor: image formats (jpg, png, gif, tiff, heic, bmp, webp).

For photos the goal is a sortable, album-friendly name; camera metadata is
king. EXIF lives in the file HEAD, so even truncated photos usually yield
it. Evidence strategy, in priority order:

1. EXIF / XMP High (>=.85): an XMP preserved-original-filename tag is a
   direct hit (.97). Otherwise EXIF ``DateTimeOriginal`` (falling back to
   ``DateTimeDigitized`` aka "CreateDate", then ``DateTime``) combined with
   camera ``Model`` (.9), or the datetime alone (.87).
2. Embedded text Medium (>=.5): PNG ``tEXt``/``iTXt`` Title/Description,
   JPEG COM comment (>=3 clean words), XMP ``dc:title``, EXIF
   ``ImageDescription``.
3. Descriptor Low (>=.15): ``"photo {width}x{height}"``.

Pillow's ``Image.open`` is used lazily (it reads headers only); ``.load()``
is never called, so truncated/garbage pixel data cannot trigger a decode
crash or force a full-image decode. If Pillow cannot open the file at all,
a hand-rolled JPEG marker-walk + TIFF-IFD reader salvages the three
datetime tags and Model from a raw ``Exif\\0\\0`` APP1 segment
(``damaged=True``). HEIC uses ``pillow_heif`` if importable (registers a
normal Pillow opener, no extra code needed); otherwise a best-effort
``ftyp``-box + embedded-TIFF scan is used.

Read caps: our own head read is bounded to 4 MB (``_READ_CAP``); the
JPEG manual marker walk only looks at the first 1 MB of that head.
"""

from __future__ import annotations

import re
import struct
from datetime import datetime

from ..core.plugin import BAND_LOW, BAND_MEDIUM, Evidence, Extractor, NameCandidate

try:
    from PIL import Image
except Exception:  # pragma: no cover - Pillow is a pinned dependency
    Image = None  # type: ignore[assignment]

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover - degrade to manual HEIC fallback
    pass

_READ_CAP = 4 * 1024 * 1024
_JPEG_SALVAGE_WINDOW = 1024 * 1024
_STEM_MAX = 80

# EXIF tag ids we care about (see Exif 2.3 spec).
_TAG_IMAGE_DESCRIPTION = 0x010E  # 270, 0th IFD
_TAG_MAKE = 0x010F  # 271, 0th IFD
_TAG_MODEL = 0x0110  # 272, 0th IFD
_TAG_DATETIME = 0x0132  # 306, 0th IFD
_TAG_EXIF_IFD_PTR = 0x8769  # 34665, 0th IFD -> Exif sub-IFD offset
_TAG_GPS_IFD_PTR = 0x8825  # 34853, 0th IFD -> GPS sub-IFD offset
_TAG_DATETIME_ORIGINAL = 0x9003  # 36867, Exif sub-IFD
_TAG_DATETIME_DIGITIZED = 0x9004  # 36868, Exif sub-IFD ("CreateDate")

_DT_RE = re.compile(r"^(\d{4}):(\d{2}):(\d{2}) (\d{2}):(\d{2}):(\d{2})$")

# Best-effort byte-level XMP scan (no XML parser -> no XXE surface, and
# Pillow's own getxmp() requires an optional defusedxml dependency we don't
# have). These patterns match both the common element form
# (``<photoshop:PreservedFileName>NAME</...>``) and the attribute form
# (``exif:RawFileName="NAME"``) used by different XMP writers.
_PRESERVED_NAME_RE = re.compile(
    rb'(?:Preserved|Raw)FileName(?:[^>"]{0,40}>|="\s*)([^<"]{1,200})',
    re.IGNORECASE,
)
_XMP_TITLE_RE = re.compile(
    rb"<dc:title>.{0,300}?<rdf:li[^>]{0,80}>([^<]{1,200})</rdf:li>",
    re.IGNORECASE | re.DOTALL,
)
_TIFF_SIG_RE = re.compile(rb"II\x2a\x00|MM\x00\x2a")

_TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}


class ImageExtractor(Extractor):
    types = {"jpg", "png", "gif", "tiff", "heic", "bmp", "webp"}

    def extract(self, path: str, size: int) -> Evidence:
        ev = Evidence()
        try:
            with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
                head = fh.read(_READ_CAP)
        except OSError:
            return ev
        if not head:
            return ev

        img = None
        if Image is not None:
            try:
                img = Image.open(path)
            except Exception:
                img = None

        if img is not None:
            try:
                _from_pillow(img, head, ev)
            except Exception:
                pass
        else:
            try:
                _manual_jpeg_salvage(head, ev)
            except Exception:
                pass
            if not ev.candidates:
                try:
                    _manual_heic_salvage(head, ev)
                except Exception:
                    pass

        ev.candidates.sort(key=lambda c: c.confidence, reverse=True)
        return ev


EXTRACTOR = ImageExtractor()


# --------------------------------------------------------------------------
# Pillow-backed path
# --------------------------------------------------------------------------


def _from_pillow(img: "Image.Image", head: bytes, ev: Evidence) -> None:
    exif = None
    try:
        exif = img.getexif()
    except Exception:
        exif = None

    if exif:
        tags, gps = _tags_from_pillow_exif(exif)
        if tags:
            _apply_exif_tags(tags, ev, damaged=False, source_prefix="exif-")
        _apply_gps(gps, ev)

    preserved, xmp_title = _scan_xmp(head)
    if preserved:
        stem = _strip_ext(preserved)
        if stem:
            ev.fields["preserved_filename"] = stem
            ev.candidates.append(NameCandidate(stem, 0.97, "xmp-preserved-filename"))

    ev.candidates.extend(_text_candidates(img))

    if xmp_title and _looks_like_text(xmp_title):
        ev.candidates.append(NameCandidate(_trim(xmp_title), 0.55, "xmp-dc-title"))

    if not ev.candidates:
        desc_cand = _descriptor_candidate(img)
        if desc_cand is not None:
            ev.candidates.append(desc_cand)


def _tags_from_pillow_exif(exif) -> tuple[dict[int, object], dict[int, object]]:
    tags: dict[int, object] = {}
    for tag in (_TAG_MAKE, _TAG_MODEL, _TAG_IMAGE_DESCRIPTION, _TAG_DATETIME):
        try:
            value = exif.get(tag)
        except Exception:
            value = None
        if value is not None:
            tags[tag] = value

    sub: dict[int, object] = {}
    try:
        sub = exif.get_ifd(_TAG_EXIF_IFD_PTR) or {}
    except Exception:
        sub = {}
    for tag in (_TAG_DATETIME_ORIGINAL, _TAG_DATETIME_DIGITIZED):
        value = sub.get(tag)
        if value is not None:
            tags[tag] = value

    gps: dict[int, object] = {}
    try:
        gps = exif.get_ifd(_TAG_GPS_IFD_PTR) or {}
    except Exception:
        gps = {}
    return tags, gps


def _apply_gps(gps: dict[int, object], ev: Evidence) -> None:
    if not gps:
        return
    lat = _dms_to_decimal(gps.get(2), gps.get(1))
    lon = _dms_to_decimal(gps.get(4), gps.get(3))
    if lat is not None and lon is not None:
        ev.fields["gps"] = f"{lat:.6f},{lon:.6f}"


def _dms_to_decimal(dms: object, ref: object) -> float | None:
    if not dms or ref is None:
        return None
    try:
        deg, minute, sec = (float(part) for part in dms)  # type: ignore[misc]
    except Exception:
        return None
    value = deg + minute / 60.0 + sec / 3600.0
    if isinstance(ref, str) and ref.strip().upper() in ("S", "W"):
        value = -value
    return value


def _text_candidates(img: "Image.Image") -> list[NameCandidate]:
    out: list[NameCandidate] = []
    info = getattr(img, "info", {}) or {}

    title = info.get("Title")
    if title and _looks_like_text(str(title)):
        out.append(NameCandidate(_trim(str(title)), 0.55, "image-text-title"))
    else:
        desc = info.get("Description")
        if desc and _looks_like_text(str(desc)):
            out.append(NameCandidate(_trim(str(desc)), 0.5, "image-text-description"))

    comment = info.get("comment")
    if comment:
        if isinstance(comment, bytes):
            comment = comment.decode("utf-8", "replace")
        if _looks_like_text(comment):
            out.append(NameCandidate(_trim(comment), 0.5, "jpeg-comment"))

    return out


def _descriptor_candidate(img: "Image.Image") -> NameCandidate | None:
    try:
        w, h = img.size
    except Exception:
        return None
    if not w or not h:
        return None
    return NameCandidate(f"photo {w}x{h}", BAND_LOW + 0.05, "image-dimensions")


# --------------------------------------------------------------------------
# XMP (byte-level, no XML parser)
# --------------------------------------------------------------------------


def _scan_xmp(head: bytes) -> tuple[str | None, str | None]:
    preserved = None
    title = None
    if b"FileName" in head:
        m = _PRESERVED_NAME_RE.search(head)
        if m:
            preserved = m.group(1).decode("utf-8", "replace").strip() or None
    if b"dc:title" in head:
        m = _XMP_TITLE_RE.search(head)
        if m:
            title = m.group(1).decode("utf-8", "replace").strip() or None
    return preserved, title


def _strip_ext(name: str) -> str:
    stem, dot, ext = name.rpartition(".")
    if dot and 1 <= len(ext) <= 5 and ext.isalnum():
        return stem
    return name


# --------------------------------------------------------------------------
# Shared EXIF-tag -> candidate logic (used by both Pillow and manual paths)
# --------------------------------------------------------------------------


def _clean_str(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    if not isinstance(value, str):
        return None
    value = value.replace("\x00", "").strip()
    return value or None


def _parse_exif_datetime(value: object) -> datetime | None:
    text = _clean_str(value)
    if not text:
        return None
    m = _DT_RE.match(text)
    if not m or m.group(1) == "0000":
        return None
    try:
        return datetime.strptime(text, "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def _looks_like_text(s: str) -> bool:
    s = s.strip()
    if len(s.split()) < 3:
        return False
    clean = sum(c.isalnum() or c.isspace() or c in ".,'-!" for c in s)
    return clean >= len(s) * 0.6


def _trim(s: str, limit: int = _STEM_MAX) -> str:
    s = s.strip()
    if len(s) <= limit:
        return s
    return s[:limit].rsplit(" ", 1)[0]


def _apply_exif_tags(
    tags: dict[int, object], ev: Evidence, *, damaged: bool, source_prefix: str
) -> None:
    dt = None
    dt_source = ""
    for tag, label in (
        (_TAG_DATETIME_ORIGINAL, "datetime-original"),
        (_TAG_DATETIME_DIGITIZED, "createdate"),
        (_TAG_DATETIME, "datetime"),
    ):
        dt = _parse_exif_datetime(tags.get(tag))
        if dt is not None:
            dt_source = label
            break

    model = _clean_str(tags.get(_TAG_MODEL))
    make = _clean_str(tags.get(_TAG_MAKE))

    if dt is not None:
        ev.fields["datetime"] = dt.strftime("%Y-%m-%d %H:%M:%S")
        if model:
            ev.fields["model"] = model
            ev.candidates.append(
                NameCandidate(
                    name=f"{dt:%Y-%m-%d %H.%M.%S} {model}",
                    confidence=0.9,
                    source=f"{source_prefix}{dt_source}-model",
                )
            )
        else:
            ev.candidates.append(
                NameCandidate(
                    name=f"{dt:%Y-%m-%d %H.%M.%S}",
                    confidence=0.87,
                    source=f"{source_prefix}{dt_source}",
                )
            )
    if make and "make" not in ev.fields:
        ev.fields["make"] = make

    desc = _clean_str(tags.get(_TAG_IMAGE_DESCRIPTION))
    if desc and _looks_like_text(desc):
        ev.candidates.append(
            NameCandidate(_trim(desc), BAND_MEDIUM, f"{source_prefix}image-description")
        )

    if damaged:
        ev.damaged = True


# --------------------------------------------------------------------------
# Manual salvage: hand-rolled TIFF-IFD reader (shared by JPEG + HEIC paths)
# --------------------------------------------------------------------------


def _parse_tiff_exif(tiff: bytes) -> dict[int, object]:
    if len(tiff) < 8:
        return {}
    if tiff[:2] == b"II":
        endian = "<"
    elif tiff[:2] == b"MM":
        endian = ">"
    else:
        return {}
    try:
        magic = struct.unpack_from(endian + "H", tiff, 2)[0]
    except struct.error:
        return {}
    if magic != 42:
        return {}
    try:
        ifd0_offset = struct.unpack_from(endian + "I", tiff, 4)[0]
    except struct.error:
        return {}

    result: dict[int, object] = {}
    ifd0 = _read_ifd(tiff, ifd0_offset, endian)
    result.update(ifd0)

    exif_ptr = ifd0.get(_TAG_EXIF_IFD_PTR)
    if isinstance(exif_ptr, int) and 0 <= exif_ptr < len(tiff):
        try:
            sub = _read_ifd(tiff, exif_ptr, endian)
        except Exception:
            sub = {}
        result.update(sub)
    return result


def _read_ifd(tiff: bytes, offset: int, endian: str) -> dict[int, object]:
    out: dict[int, object] = {}
    if offset <= 0 or offset + 2 > len(tiff):
        return out
    try:
        count = struct.unpack_from(endian + "H", tiff, offset)[0]
    except struct.error:
        return out
    entry_off = offset + 2
    for i in range(min(count, 200)):  # bound against a hostile entry count
        pos = entry_off + i * 12
        if pos + 12 > len(tiff):
            break
        try:
            tag, typ, cnt = struct.unpack_from(endian + "HHI", tiff, pos)
        except struct.error:
            break
        size = _TYPE_SIZES.get(typ, 1) * cnt
        if size < 0:
            continue
        if size <= 4:
            value_bytes = tiff[pos + 8 : pos + 8 + size]
        else:
            try:
                voff = struct.unpack_from(endian + "I", tiff, pos + 8)[0]
            except struct.error:
                continue
            if voff < 0 or voff + size > len(tiff):
                continue
            value_bytes = tiff[voff : voff + size]
        try:
            value = _decode_tiff_value(value_bytes, typ, endian)
        except Exception:
            continue
        if value is not None:
            out[tag] = value
    return out


def _decode_tiff_value(raw: bytes, typ: int, endian: str) -> object:
    if typ == 2:  # ASCII
        return raw.split(b"\x00", 1)[0].decode("ascii", "replace")
    if typ == 3 and len(raw) >= 2:  # SHORT
        return struct.unpack_from(endian + "H", raw, 0)[0]
    if typ == 4 and len(raw) >= 4:  # LONG
        return struct.unpack_from(endian + "I", raw, 0)[0]
    return None


def _manual_jpeg_salvage(head: bytes, ev: Evidence) -> None:
    if head[:2] != b"\xff\xd8":
        return
    window = head[:_JPEG_SALVAGE_WINDOW]
    n = len(window)
    pos = 2
    while pos + 4 <= n:
        if window[pos] != 0xFF:
            pos += 1
            continue
        marker = window[pos + 1]
        if marker == 0xFF:  # fill byte
            pos += 1
            continue
        if marker in (0x00, 0x01) or 0xD0 <= marker <= 0xD9:
            # no length field on these; SOI/EOI/RSTn/TEM
            pos += 2
            if marker == 0xD9:  # EOI
                break
            continue
        try:
            seg_len = struct.unpack_from(">H", window, pos + 2)[0]
        except struct.error:
            break
        if seg_len < 2:
            break
        seg_start = pos + 4
        payload_len = seg_len - 2
        if marker == 0xDA:  # start of scan -> entropy-coded data follows
            break
        if marker == 0xE1 and window[seg_start : seg_start + 6] == b"Exif\x00\x00":
            tiff = window[seg_start + 6 : seg_start + payload_len]
            tags = _parse_tiff_exif(tiff)
            if tags:
                _apply_exif_tags(tags, ev, damaged=True, source_prefix="jpeg-manual-exif-")
            break
        pos = seg_start + payload_len


def _manual_heic_salvage(head: bytes, ev: Evidence) -> None:
    # Best-effort: HEIC/HEIF is an ISO-BMFF container. A full box walk to
    # locate the 'Exif' item via meta/iinf/iloc is out of scope here; we
    # look for a standard TIFF header directly, which is how most HEIC
    # writers embed the Exif item payload.
    if len(head) < 12 or head[4:8] != b"ftyp":
        return
    tried = 0
    for m in _TIFF_SIG_RE.finditer(head):
        if tried >= 20:
            break
        tried += 1
        tags = _parse_tiff_exif(head[m.start() :])
        if tags:
            _apply_exif_tags(tags, ev, damaged=True, source_prefix="heic-manual-exif-")
            if ev.candidates:
                return
