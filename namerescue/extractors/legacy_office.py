"""Extractor: legacy Office & RTF (doc, xls, ppt, rtf).

Evidence strategy (see docs/work-packages/WP-02-office-legacy.md):

1. OLE ``\\x05SummaryInformation`` / ``\\x05DocumentSummaryInformation``
   streams, read via ``olefile`` -- Title (+ created date) is High
   confidence explicit authored metadata.
2. Content scrape (Medium/Low): locate the well-known content stream for
   each legacy format (``WordDocument``, ``Workbook``, ``PowerPoint
   Document``) by name and signature-scan it for readable text -- this is
   deliberately NOT a full FIB/BIFF/PPT-record parser, just enough
   structure-aware scanning to find a plausible first line of text.
3. RTF is not an OLE container: the ``{\\info{\\title ...}}`` group gives a
   High-confidence title; otherwise the first wordy line of de-control-worded
   body text gives Medium/Low.
4. Damaged OLE: if the normal ``olefile``-based read produces no usable
   title/created date (the library rejects the file, or the directory/FAT
   metadata is gone but the file's actual stream bytes survive -- the usual
   shape of disk-recovery damage), fall back to a tolerant raw byte scan for
   the property-set stream signature (``FE FF 00 00``) and hand-parse the
   property set directly out of the raw bytes. Salvage of this kind sets
   ``Evidence.damaged = True``.

Read caps: every stream we read ourselves (WordDocument/Workbook/PowerPoint
Document, and the raw bytes used for RTF parsing / damaged-OLE salvage) is
bounded to ``_STREAM_READ_CAP`` (8 MB) / ``_FILE_READ_CAP`` (16 MB total).
``olefile`` itself performs the normal OLE directory/FAT navigation on the
open file handle; we do not additionally buffer the whole file for that
part, only for our own scans.

This module only does signature scanning of old binary record formats
(BIFF, PPT records), never a full parse -- keep it that way; a hostile or
truncated file must never cause more than a bounded, linear scan.
"""

from __future__ import annotations

import re
import struct
from datetime import datetime, timedelta

import olefile

from ..core.plugin import BAND_HIGH, BAND_LOW, BAND_MEDIUM, Evidence, Extractor, NameCandidate

_FILE_READ_CAP = 16 * 1024 * 1024  # 16 MB per file total
_STREAM_READ_CAP = 8 * 1024 * 1024  # 8 MB per stream
_STEM_MAX = 80

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_RTF_MAGIC = b"{\\rtf"

# MS-OLEPS well-known FMTIDs (not validated on the happy path -- olefile
# resolves streams by name -- but used as an extra sanity check when
# tolerant-scanning raw, possibly-corrupt bytes for a property set).
_PROPSET_MAGIC = b"\xfe\xff\x00\x00"

_BOUNDSHEET_RECORD = 0x0085
_PPT_TEXT_CHARS_ATOM = 0x0FA0
_PPT_TEXT_BYTES_ATOM = 0x0FA8

_SHEET_DEFAULT_RE = re.compile(r"^sheet\d*$", re.IGNORECASE)
_PRINTABLE_RUN_RE = re.compile("[^\\x00-\\x1f\\x7f�]{4,}")
_ALLOWED_PUNCT = set(" .,;:!?'\"()-_/&%$#@")

_RTF_INFO_TITLE_RE = re.compile(r"\\info.*?\{\\title([^}]*)\}", re.DOTALL)
_RTF_CONTROL_RE = re.compile(r"\\'[0-9a-fA-F]{2}|\\[a-zA-Z]+-?\d*\s?|[{}]")


def _clean_str(value: object) -> str | None:
    """Decode/normalize a raw metadata value; empty/whitespace -> None."""
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("cp1252", errors="replace")
    if not isinstance(value, str):
        return None
    value = value.strip().strip("\x00").strip()
    return value or None


def _printable_ratio(s: str) -> float:
    if not s:
        return 0.0
    good = sum(1 for c in s if c.isalnum() or c in _ALLOWED_PUNCT)
    return good / len(s)


def _first_wordy_line(text: str, min_words: int = 3, min_ratio: float = 0.6) -> str | None:
    """Find the first run of "reasonably printable" text with >= min_words."""
    for run in _PRINTABLE_RUN_RE.findall(text):
        candidate = run.strip()
        if not candidate:
            continue
        if len(candidate.split()) < min_words:
            continue
        if _printable_ratio(candidate) < min_ratio:
            continue
        return candidate
    return None


def _stem(text: str) -> str:
    return text[:_STEM_MAX].strip()


class LegacyOfficeExtractor(Extractor):
    types = {"doc", "xls", "ppt", "rtf"}

    def extract(self, path: str, size: int) -> Evidence:
        try:
            with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
                raw = fh.read(_FILE_READ_CAP)
        except OSError:
            return Evidence()
        if not raw:
            return Evidence()

        try:
            if raw.startswith(_RTF_MAGIC):
                return self._extract_rtf(raw)
            if raw.startswith(_OLE_MAGIC):
                return self._extract_ole(path, raw)
        except Exception:  # noqa: BLE001 - corrupt input is the normal case
            return Evidence()
        return Evidence()

    # -- OLE family (doc/xls/ppt) -----------------------------------------

    def _extract_ole(self, path: str, raw: bytes) -> Evidence:
        ev = Evidence()
        title = created = None
        subject = author = company = category = None
        content_candidate: NameCandidate | None = None

        try:
            with olefile.OleFileIO(path) as ole:
                try:
                    md = ole.get_metadata()
                    title = _clean_str(md.title)
                    subject = _clean_str(md.subject)
                    author = _clean_str(md.author)
                    created = md.create_time if isinstance(md.create_time, datetime) else None
                    company = _clean_str(getattr(md, "company", None))
                    category = _clean_str(getattr(md, "category", None))
                except Exception:  # noqa: BLE001 - salvage what we can
                    pass
                try:
                    content_candidate = self._scrape_content_streams(ole)
                except Exception:  # noqa: BLE001
                    content_candidate = None
        except Exception:  # noqa: BLE001 - olefile rejected the container
            pass

        if title is None and created is None:
            salvage = _salvage_property_set(raw)
            if salvage:
                title = salvage.get("title") or title
                created = salvage.get("created") or created
                if title or created:
                    ev.damaged = True

        for key, value in (
            ("title", title),
            ("author", author),
            ("subject", subject),
            ("company", company),
            ("category", category),
        ):
            if value:
                ev.fields[key] = value

        if title and created:
            ev.candidates.append(
                NameCandidate(
                    name=_stem(f"{created:%Y-%m-%d} {title}"),
                    confidence=BAND_HIGH,
                    source="ole-summary-title-created",
                )
            )
        elif title:
            ev.candidates.append(
                NameCandidate(name=_stem(title), confidence=BAND_HIGH, source="ole-summary-title")
            )
        elif created:
            ev.candidates.append(
                NameCandidate(
                    name=_stem(f"{created:%Y-%m-%d}"),
                    confidence=BAND_MEDIUM,
                    source="ole-summary-created",
                )
            )

        if content_candidate is not None:
            ev.candidates.append(content_candidate)

        return ev

    def _scrape_content_streams(self, ole: "olefile.OleFileIO") -> NameCandidate | None:
        names = {}
        for entry in ole.listdir(streams=True, storages=False):
            names[entry[-1].lower()] = "/".join(entry)

        if "worddocument" in names:
            data = self._read_stream(ole, names["worddocument"])
            if data:
                return _scrape_word_stream(data)
        if "workbook" in names:
            data = self._read_stream(ole, names["workbook"])
            if data:
                return _scrape_workbook_stream(data)
        if "powerpoint document" in names:
            data = self._read_stream(ole, names["powerpoint document"])
            if data:
                return _scrape_ppt_stream(data)
        return None

    @staticmethod
    def _read_stream(ole: "olefile.OleFileIO", name: str) -> bytes:
        try:
            with ole.openstream(name) as fh:
                return fh.read(_STREAM_READ_CAP)
        except Exception:  # noqa: BLE001 - corrupt/missing stream, salvage nothing
            return b""

    # -- RTF -----------------------------------------------------------------

    def _extract_rtf(self, raw: bytes) -> Evidence:
        ev = Evidence()
        head = raw[:_STREAM_READ_CAP]
        text = head.decode("cp1252", errors="replace")

        match = _RTF_INFO_TITLE_RE.search(text)
        if match:
            title = _rtf_strip_controls(match.group(1)).strip()
            if title:
                ev.fields["title"] = title
                ev.candidates.append(
                    NameCandidate(name=_stem(title), confidence=BAND_HIGH, source="rtf-info-title")
                )
                return ev

        body = _rtf_strip_controls(text)
        line = _first_wordy_line(body)
        if line:
            ratio = _printable_ratio(line)
            band = BAND_MEDIUM if ratio >= 0.9 else BAND_LOW
            ev.candidates.append(
                NameCandidate(name=_stem(line), confidence=band, source="rtf-first-line")
            )
        return ev


def _rtf_strip_controls(s: str) -> str:
    return _RTF_CONTROL_RE.sub(" ", s)


def _scrape_word_stream(data: bytes) -> NameCandidate | None:
    best: tuple[str, float] | None = None
    for encoding in ("utf-16-le", "cp1252"):
        text = data.decode(encoding, errors="replace")
        line = _first_wordy_line(text)
        if line is None:
            continue
        ratio = _printable_ratio(line)
        if best is None or ratio > best[1]:
            best = (line, ratio)
    if best is None:
        return None
    line, ratio = best
    band = BAND_MEDIUM if ratio >= 0.9 else BAND_LOW
    return NameCandidate(name=_stem(line), confidence=band, source="doc-first-line")


def _scrape_workbook_stream(data: bytes) -> NameCandidate | None:
    names: list[str] = []
    pos = 0
    n = len(data)
    while pos + 4 <= n:
        rec_type, rec_len = struct.unpack_from("<HH", data, pos)
        pos += 4
        if pos + rec_len > n:
            break
        if rec_type == _BOUNDSHEET_RECORD and rec_len >= 8:
            rec = data[pos : pos + rec_len]
            cch = rec[6]
            grbit = rec[7]
            unicode_name = bool(grbit & 0x01)
            name_len_bytes = cch * (2 if unicode_name else 1)
            name_bytes = rec[8 : 8 + name_len_bytes]
            try:
                if unicode_name:
                    name = name_bytes.decode("utf-16-le", errors="replace")
                else:
                    name = name_bytes.decode("cp1252", errors="replace")
            except Exception:  # noqa: BLE001
                name = ""
            name = name.strip()
            if name and not _SHEET_DEFAULT_RE.match(name):
                names.append(name)
        pos += rec_len
    if not names:
        return None
    stem = _stem(", ".join(names[:5]))
    return NameCandidate(name=stem, confidence=BAND_MEDIUM, source="xls-boundsheet")


def _scrape_ppt_stream(data: bytes) -> NameCandidate | None:
    pos = 0
    n = len(data)
    while pos + 8 <= n:
        rec_type = struct.unpack_from("<H", data, pos + 2)[0]
        rec_len = struct.unpack_from("<I", data, pos + 4)[0]
        body_start = pos + 8
        body_end = body_start + rec_len
        if body_end > n:
            break
        if rec_type in (_PPT_TEXT_CHARS_ATOM, _PPT_TEXT_BYTES_ATOM):
            body = data[body_start:body_end]
            encoding = "utf-16-le" if rec_type == _PPT_TEXT_CHARS_ATOM else "cp1252"
            text = body.decode(encoding, errors="replace")
            line = _first_wordy_line(text)
            if line:
                ratio = _printable_ratio(line)
                band = BAND_MEDIUM if ratio >= 0.9 else BAND_LOW
                return NameCandidate(name=_stem(line), confidence=band, source="ppt-text-atom")
        pos = body_end
    return None


# -- Damaged-OLE tolerant salvage: raw property-set-stream scanning ---------


def _salvage_property_set(raw: bytes) -> dict[str, object] | None:
    """Scan raw bytes for a property-set stream (FE FF 00 00 magic) and
    tolerantly hand-parse Title/Created out of it, ignoring OLE directory
    and FAT structures entirely (they may be gone -- only the stream's own
    bytes need to have survived).
    """
    n = len(raw)
    start = 0
    while True:
        idx = raw.find(_PROPSET_MAGIC, start)
        if idx == -1:
            return None
        try:
            result = _parse_property_set_at(raw, idx, n)
        except Exception:  # noqa: BLE001 - never let a bad match crash the scan
            result = None
        if result:
            return result
        start = idx + 1


def _parse_property_set_at(raw: bytes, base: int, n: int) -> dict[str, object] | None:
    if base + 48 > n:
        return None
    (num_propsets,) = struct.unpack_from("<I", raw, base + 24)
    if num_propsets not in (1, 2):
        return None
    (offset0,) = struct.unpack_from("<I", raw, base + 44)
    propset_start = base + offset0
    if propset_start < base or propset_start + 8 > n:
        return None
    _propset_size, num_props = struct.unpack_from("<II", raw, propset_start)
    if not (0 < num_props < 512):
        return None

    result: dict[str, object] = {}
    for i in range(num_props):
        entry_off = propset_start + 8 + i * 8
        if entry_off + 8 > n:
            break
        prop_id, prop_off = struct.unpack_from("<II", raw, entry_off)
        value_pos = propset_start + prop_off
        if value_pos < propset_start or value_pos + 8 > n:
            continue
        (vt,) = struct.unpack_from("<I", raw, value_pos)
        try:
            if vt == 30 and prop_id == 2 and "title" not in result:  # VT_LPSTR title
                (count,) = struct.unpack_from("<I", raw, value_pos + 4)
                if 0 < count < 512 and value_pos + 8 + count <= n:
                    raw_bytes = raw[value_pos + 8 : value_pos + 8 + count - 1]
                    title = raw_bytes.replace(b"\x00", b"").decode("cp1252", errors="replace").strip()
                    if title:
                        result["title"] = title
            elif vt == 64 and prop_id == 12 and "created" not in result:  # VT_FILETIME created
                if value_pos + 12 <= n:
                    lo, hi = struct.unpack_from("<II", raw, value_pos + 4)
                    ticks = lo + (hi << 32)
                    if 0 < ticks < (1 << 62):
                        result["created"] = datetime(1601, 1, 1) + timedelta(microseconds=ticks // 10)
        except Exception:  # noqa: BLE001 - one bad property must not abort the scan
            continue

    return result or None


EXTRACTOR = LegacyOfficeExtractor()
