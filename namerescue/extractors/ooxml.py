"""Extractor: modern Office (docx, xlsx, pptx) — OOXML zip packages.

WP-01. Evidence strategy, in priority order:

1. Authored core properties (``docProps/core.xml``: ``dc:title``,
   ``dc:creator``, ``dcterms:created``, ``dcterms:modified``; also
   ``docProps/app.xml``: ``Company``, ``TitlesOfParts``) -> High band.
   Template-default titles ("Document1", "Book1", "Slide 1", ...) are
   treated as absent.
2. Content-derived heuristics (first Heading1/Title paragraph or first
   substantial paragraph for docx; named sheets + header row for xlsx;
   title placeholder text for pptx) -> Medium band.
3. Salvage mode: when ``zipfile`` refuses the archive (damaged central
   directory -- very common for recovered files, since the directory sits
   at the *end* and a truncated tail leaves early members intact), scan
   raw bytes for local-file-header signatures (``PK\\x03\\x04``) and
   inflate ``docProps/core.xml`` and the first content part member by
   member. Sets ``Evidence.damaged = True``.

Reads are bounded: at most 4 MB of inflated content per ``extract()`` call
(``_Budget``), individual parts capped at 2 MB, and the raw salvage scan
window capped at 16 MB. Namespaces vary by producer, so all XML matching is
by local (unprefixed) tag/attribute name. Uses only stdlib ``zipfile`` /
``xml.etree.ElementTree`` / ``zlib`` -- deliberately not python-docx or
openpyxl, which are strict parsers that fail on exactly the damaged files
this tool targets.

Known simplification: the xlsx header-row heuristic and salvage's "first
content part" both assume the first sheet/slide is named ``sheet1.xml`` /
``slide1.xml`` (true for the overwhelming majority of real producers);
sheets renumbered by hand-editing the package are not specially handled.
"""

from __future__ import annotations

import io
import re
import struct
import zipfile
import zlib
from xml.etree import ElementTree as ET

from ..core.plugin import BAND_HIGH, BAND_LOW, BAND_MEDIUM, Evidence, Extractor, NameCandidate

_MAX_INFLATE = 4 * 1024 * 1024  # total decompressed bytes budget per extract()
_MAX_PART_READ = 2 * 1024 * 1024  # per-part read cap
_MAX_SALVAGE_SCAN = 16 * 1024 * 1024  # raw-byte window scanned for local headers
_STEM_MAX = 120

_LOCAL_HEADER_SIG = b"PK\x03\x04"

_TEMPLATE_TITLE_RE = re.compile(
    r"^(document|presentation|book|workbook|sheet|slide)\s*\d*$", re.IGNORECASE
)
_DEFAULT_SHEET_RE = re.compile(r"^sheet\s*\d+$", re.IGNORECASE)
_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
_HEADING_STYLES = {"heading1", "title"}


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


class _Budget:
    """Tracks a shrinking byte allowance across several bounded reads."""

    __slots__ = ("remaining",)

    def __init__(self, total: int) -> None:
        self.remaining = total

    def take(self, n: int) -> int:
        n = max(0, min(n, self.remaining))
        self.remaining -= n
        return n


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _trim(text: str, limit: int = _STEM_MAX) -> str:
    s = " ".join(text.split())
    if len(s) <= limit:
        return s
    cut = s[:limit]
    return cut.rsplit(" ", 1)[0] if " " in cut else cut


def _clean_title(raw: str | None) -> str | None:
    if not raw:
        return None
    t = " ".join(raw.split())
    if not t or _TEMPLATE_TITLE_RE.match(t):
        return None
    return t


def _is_default_sheet_name(name: str) -> bool:
    return bool(_DEFAULT_SHEET_RE.match(name.strip()))


def _date_prefix(created: str) -> str | None:
    m = _DATE_RE.match(created.strip())
    return m.group(1) if m else None


def _is_number(s: str) -> bool:
    try:
        float(s.strip())
    except ValueError:
        return False
    return True


def _looks_like_header(values: list[str]) -> bool:
    if not values:
        return False
    non_empty = [v for v in values if v.strip()]
    if not non_empty:
        return False
    non_numeric = sum(1 for v in non_empty if not _is_number(v))
    return non_numeric / len(non_empty) > 0.5


# --------------------------------------------------------------------------
# XML field extraction (core.xml / app.xml) -- ET first, regex fallback for
# truncated/damaged XML so salvage mode can still recover a title.
# --------------------------------------------------------------------------

_CORE_TAGS = ("title", "creator", "created", "modified")
_APP_TAGS = ("Company", "TitlesOfParts")


def _regex_fields(data: bytes, tags: tuple[str, ...]) -> dict[str, str]:
    out: dict[str, str] = {}
    for tag in tags:
        tag_b = re.escape(tag.encode())
        pattern = rb"<(?:\w+:)?" + tag_b + rb"[^>]*>(.*?)</(?:\w+:)?" + tag_b + rb">"
        m = re.search(pattern, data, re.DOTALL | re.IGNORECASE)
        if m:
            text = m.group(1).decode("utf-8", "replace").strip()
            if text:
                out[tag] = text
    return out


def _parse_core_bytes(data: bytes) -> dict[str, str]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return _regex_fields(data, _CORE_TAGS)
    except Exception:  # noqa: BLE001 - defensive on hostile input
        return {}
    out: dict[str, str] = {}
    for el in root.iter():
        name = _local_name(el.tag).lower()
        if name in _CORE_TAGS and name not in out and el.text and el.text.strip():
            out[name] = el.text.strip()
    return out


def _parse_app_bytes(data: bytes) -> dict[str, str]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return _regex_fields(data, _APP_TAGS)
    except Exception:  # noqa: BLE001 - defensive on hostile input
        return {}
    out: dict[str, str] = {}
    for el in root.iter():
        name = _local_name(el.tag)
        if name in _APP_TAGS and name not in out and el.text and el.text.strip():
            out[name] = el.text.strip()
    return out


# --------------------------------------------------------------------------
# Content-part scanners (stream-parse via iterparse so a truncated part
# still yields whatever complete elements preceded the cut).
# --------------------------------------------------------------------------


def _docx_paragraph_text(p_el: ET.Element) -> str:
    return "".join(t.text or "" for t in p_el.iter() if _local_name(t.tag) == "t").strip()


def _docx_style(p_el: ET.Element) -> str | None:
    for child in p_el.iter():
        if _local_name(child.tag) == "pStyle":
            for k, v in child.attrib.items():
                if _local_name(k) == "val":
                    return v
    return None


def _scan_docx(data: bytes) -> tuple[str | None, str | None]:
    """Return ``(heading_text, first_paragraph_text)`` from document.xml bytes."""
    heading: str | None = None
    first_para: str | None = None
    try:
        for _, el in ET.iterparse(io.BytesIO(data), events=("end",)):
            if _local_name(el.tag) != "p":
                continue
            text = _docx_paragraph_text(el)
            style = _docx_style(el)
            if heading is None and text and style and style.lower() in _HEADING_STYLES:
                heading = text
            if first_para is None and text and len(text.split()) >= 3:
                first_para = text
            el.clear()
            if heading and first_para:
                break
    except ET.ParseError:
        pass
    except Exception:  # noqa: BLE001 - defensive on hostile input
        pass
    return heading, first_para


def _scan_workbook_sheets(data: bytes) -> list[str]:
    names: list[str] = []
    try:
        for _, el in ET.iterparse(io.BytesIO(data), events=("end",)):
            if _local_name(el.tag) == "sheet":
                for k, v in el.attrib.items():
                    if _local_name(k) == "name" and v.strip():
                        names.append(v.strip())
            el.clear()
    except ET.ParseError:
        pass
    except Exception:  # noqa: BLE001 - defensive on hostile input
        pass
    return names


def _scan_shared_strings(data: bytes) -> list[str]:
    out: list[str] = []
    try:
        for _, el in ET.iterparse(io.BytesIO(data), events=("end",)):
            if _local_name(el.tag) == "si":
                out.append("".join(t.text or "" for t in el.iter() if _local_name(t.tag) == "t"))
                el.clear()
    except ET.ParseError:
        pass
    except Exception:  # noqa: BLE001 - defensive on hostile input
        pass
    return out


def _cell_value(c_el: ET.Element, shared: list[str]) -> str:
    t = None
    for k, v in c_el.attrib.items():
        if _local_name(k) == "t":
            t = v
    if t == "inlineStr":
        for child in c_el.iter():
            if _local_name(child.tag) == "t" and child.text:
                return child.text
        return ""
    v_text = None
    for child in c_el:
        if _local_name(child.tag) == "v":
            v_text = child.text
            break
    if v_text is None:
        return ""
    if t == "s":
        try:
            idx = int(v_text)
        except ValueError:
            return ""
        return shared[idx] if 0 <= idx < len(shared) else ""
    return v_text


def _scan_first_row(data: bytes, shared: list[str]) -> list[str] | None:
    try:
        for _, el in ET.iterparse(io.BytesIO(data), events=("end",)):
            if _local_name(el.tag) != "row":
                continue
            values = [
                _cell_value(c, shared) for c in el if _local_name(c.tag) == "c"
            ]
            el.clear()
            return values or None
    except ET.ParseError:
        pass
    except Exception:  # noqa: BLE001 - defensive on hostile input
        pass
    return None


def _scan_pptx_title(data: bytes) -> str | None:
    try:
        for _, el in ET.iterparse(io.BytesIO(data), events=("end",)):
            if _local_name(el.tag) != "sp":
                continue
            is_title = False
            for ph in el.iter():
                if _local_name(ph.tag) == "ph":
                    for k, v in ph.attrib.items():
                        if _local_name(k) == "type" and v in ("title", "ctrTitle"):
                            is_title = True
            text = None
            if is_title:
                texts = [t.text for t in el.iter() if _local_name(t.tag) == "t" and t.text]
                joined = " ".join(texts).strip()
                text = joined or None
            el.clear()
            if text:
                return text
    except ET.ParseError:
        pass
    except Exception:  # noqa: BLE001 - defensive on hostile input
        pass
    return None


# --------------------------------------------------------------------------
# Normal path (intact ZIP central directory)
# --------------------------------------------------------------------------


def _safe_read(zf: zipfile.ZipFile, name: str, budget: _Budget, cap: int) -> bytes:
    """Read up to ``cap`` bytes of ``name``, charging the budget for the
    bytes actually produced (not the requested cap) so several small parts
    don't needlessly starve a later one."""
    allowance = min(cap, budget.remaining)
    if allowance <= 0:
        return b""
    try:
        with zf.open(name) as fh:
            data = fh.read(allowance)
    except (KeyError, zipfile.BadZipFile, OSError, EOFError, RuntimeError, ValueError):
        return b""
    budget.remaining -= len(data)
    return data


def _core_props_candidates(ev: Evidence, zf: zipfile.ZipFile, names: set[str], budget: _Budget) -> None:
    if "docProps/core.xml" in names:
        data = _safe_read(zf, "docProps/core.xml", budget, _MAX_PART_READ)
        if data:
            fields = _parse_core_bytes(data)
            title = _clean_title(fields.get("title"))
            creator = fields.get("creator")
            created = fields.get("created")
            modified = fields.get("modified")
            if title:
                ev.fields["title"] = title
            if creator:
                ev.fields["creator"] = creator
            if created:
                ev.fields["created"] = created
            if modified:
                ev.fields["modified"] = modified
            if title:
                date = _date_prefix(created) if created else None
                if date:
                    ev.candidates.append(
                        NameCandidate(_trim(f"{date} {title}"), BAND_HIGH, "ooxml-core-title-date")
                    )
                else:
                    ev.candidates.append(
                        NameCandidate(_trim(title), BAND_HIGH, "ooxml-core-title")
                    )
    if "docProps/app.xml" in names:
        data = _safe_read(zf, "docProps/app.xml", budget, _MAX_PART_READ)
        if data:
            fields = _parse_app_bytes(data)
            if fields.get("Company"):
                ev.fields["company"] = fields["Company"]
            if fields.get("TitlesOfParts"):
                ev.fields["titles_of_parts"] = fields["TitlesOfParts"]


def _docx_evidence(ev: Evidence, zf: zipfile.ZipFile, names: set[str], budget: _Budget) -> None:
    if "word/document.xml" not in names:
        return
    data = _safe_read(zf, "word/document.xml", budget, _MAX_PART_READ)
    if not data:
        return
    heading, first_para = _scan_docx(data)
    if heading:
        ev.fields["first_heading"] = heading
        ev.candidates.append(NameCandidate(_trim(heading), BAND_MEDIUM + 0.1, "ooxml-docx-heading"))
    elif first_para:
        ev.fields["first_paragraph"] = first_para
        ev.candidates.append(
            NameCandidate(_trim(first_para), BAND_MEDIUM, "ooxml-docx-first-paragraph")
        )


def _xlsx_evidence(ev: Evidence, zf: zipfile.ZipFile, names: set[str], budget: _Budget) -> None:
    if "xl/workbook.xml" not in names:
        return
    wb_data = _safe_read(zf, "xl/workbook.xml", budget, _MAX_PART_READ)
    sheet_names = _scan_workbook_sheets(wb_data) if wb_data else []
    named = [n for n in sheet_names if not _is_default_sheet_name(n)]
    if named:
        joined = ", ".join(named)
        ev.fields["sheets"] = joined
        ev.candidates.append(NameCandidate(_trim(joined), BAND_MEDIUM, "ooxml-xlsx-sheets"))

    sheet1 = "xl/worksheets/sheet1.xml"
    if sheet1 not in names:
        return
    shared: list[str] = []
    if "xl/sharedStrings.xml" in names:
        ss_data = _safe_read(zf, "xl/sharedStrings.xml", budget, _MAX_PART_READ)
        if ss_data:
            shared = _scan_shared_strings(ss_data)
    sheet_data = _safe_read(zf, sheet1, budget, _MAX_PART_READ)
    if not sheet_data:
        return
    header = _scan_first_row(sheet_data, shared)
    if header and _looks_like_header(header):
        joined = " ".join(v for v in header if v.strip())
        ev.fields["header_row"] = joined
        ev.candidates.append(NameCandidate(_trim(joined), BAND_MEDIUM, "ooxml-xlsx-header-row"))


def _pptx_evidence(ev: Evidence, zf: zipfile.ZipFile, names: set[str], budget: _Budget) -> None:
    slide1 = "ppt/slides/slide1.xml"
    if slide1 not in names:
        return
    data = _safe_read(zf, slide1, budget, _MAX_PART_READ)
    if not data:
        return
    title = _scan_pptx_title(data)
    if title:
        ev.fields["slide_title"] = title
        ev.candidates.append(NameCandidate(_trim(title), BAND_MEDIUM, "ooxml-pptx-title"))


def _extract_normal(zf: zipfile.ZipFile) -> Evidence:
    ev = Evidence()
    names = set(zf.namelist())
    budget = _Budget(_MAX_INFLATE)

    _core_props_candidates(ev, zf, names, budget)

    if "word/document.xml" in names:
        _docx_evidence(ev, zf, names, budget)
    elif "xl/workbook.xml" in names:
        _xlsx_evidence(ev, zf, names, budget)
    elif "ppt/presentation.xml" in names:
        _pptx_evidence(ev, zf, names, budget)

    return ev


# --------------------------------------------------------------------------
# Salvage path (damaged central directory: scan raw bytes for local file
# headers and inflate members directly).
# --------------------------------------------------------------------------


def _find_local_header(blob: bytes, member: str) -> int | None:
    name_b = member.encode("utf-8")
    idx = 0
    blob_len = len(blob)
    while True:
        idx = blob.find(_LOCAL_HEADER_SIG, idx)
        if idx == -1:
            return None
        if idx + 30 <= blob_len:
            name_len = struct.unpack_from("<H", blob, idx + 26)[0]
            end = idx + 30 + name_len
            if end <= blob_len and blob[idx + 30 : end] == name_b:
                return idx
        idx += 4


def _salvage_member(blob: bytes, member: str, budget: _Budget, cap: int) -> bytes:
    offset = _find_local_header(blob, member)
    if offset is None or offset + 30 > len(blob):
        return b""
    try:
        method = struct.unpack_from("<H", blob, offset + 8)[0]
        comp_size = struct.unpack_from("<I", blob, offset + 18)[0]
        name_len = struct.unpack_from("<H", blob, offset + 26)[0]
        extra_len = struct.unpack_from("<H", blob, offset + 28)[0]
    except struct.error:
        return b""
    data_start = offset + 30 + name_len + extra_len
    if data_start > len(blob):
        return b""
    available = len(blob) - data_start
    read_len = comp_size if 0 < comp_size <= available else available
    allowed = budget.take(min(read_len, cap))
    if allowed <= 0:
        return b""
    chunk = blob[data_start : data_start + allowed]
    if method == 0:
        return chunk
    if method == 8:
        try:
            return zlib.decompressobj(-15).decompress(chunk, cap)
        except zlib.error:
            return b""
    return b""  # unsupported compression method: nothing salvageable


def _extract_salvage(path: str) -> Evidence:
    ev = Evidence()
    ev.damaged = True
    try:
        with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
            blob = fh.read(_MAX_SALVAGE_SCAN)
    except OSError:
        return Evidence()
    if not blob:
        return Evidence()

    budget = _Budget(_MAX_INFLATE)

    core_data = _salvage_member(blob, "docProps/core.xml", budget, _MAX_PART_READ)
    if core_data:
        fields = _parse_core_bytes(core_data)
        title = _clean_title(fields.get("title"))
        creator = fields.get("creator")
        created = fields.get("created")
        if creator:
            ev.fields["creator"] = creator
        if created:
            ev.fields["created"] = created
        if title:
            ev.fields["title"] = title
            date = _date_prefix(created) if created else None
            if date:
                ev.candidates.append(
                    NameCandidate(
                        _trim(f"{date} {title}"), BAND_HIGH, "ooxml-salvage-core-title-date"
                    )
                )
            else:
                ev.candidates.append(
                    NameCandidate(_trim(title), BAND_HIGH, "ooxml-salvage-core-title")
                )

    if ev.candidates:
        return ev

    # No authored title recovered: best-effort content-derived fallback,
    # trying each subtype's primary content part in turn.
    doc_data = _salvage_member(blob, "word/document.xml", budget, _MAX_PART_READ)
    if doc_data:
        heading, first_para = _scan_docx(doc_data)
        if heading:
            ev.fields["first_heading"] = heading
            ev.candidates.append(
                NameCandidate(_trim(heading), BAND_MEDIUM, "ooxml-salvage-docx-heading")
            )
        elif first_para:
            ev.fields["first_paragraph"] = first_para
            ev.candidates.append(
                NameCandidate(
                    _trim(first_para), BAND_LOW + 0.2, "ooxml-salvage-docx-first-paragraph"
                )
            )
        return ev

    slide_data = _salvage_member(blob, "ppt/slides/slide1.xml", budget, _MAX_PART_READ)
    if slide_data:
        title = _scan_pptx_title(slide_data)
        if title:
            ev.fields["slide_title"] = title
            ev.candidates.append(
                NameCandidate(_trim(title), BAND_MEDIUM, "ooxml-salvage-pptx-title")
            )
        return ev

    wb_data = _salvage_member(blob, "xl/workbook.xml", budget, _MAX_PART_READ)
    if wb_data:
        named = [n for n in _scan_workbook_sheets(wb_data) if not _is_default_sheet_name(n)]
        if named:
            joined = ", ".join(named)
            ev.fields["sheets"] = joined
            ev.candidates.append(
                NameCandidate(_trim(joined), BAND_MEDIUM, "ooxml-salvage-xlsx-sheets")
            )

    return ev


class OoxmlExtractor(Extractor):
    """Modern Office (OOXML zip): docx, xlsx, pptx."""

    types = {"docx", "xlsx", "pptx"}

    def extract(self, path: str, size: int) -> Evidence:
        try:
            return self._extract(path)
        except Exception:  # noqa: BLE001 - contract: never raise out of extract()
            return Evidence()

    @staticmethod
    def _extract(path: str) -> Evidence:
        try:
            zf = zipfile.ZipFile(path)
        except Exception:  # noqa: BLE001 - any open failure means "try salvage"
            return _extract_salvage(path)
        try:
            with zf:
                return _extract_normal(zf)
        except Exception:  # noqa: BLE001 - corrupt member mid-read: fall back to salvage
            try:
                return _extract_salvage(path)
            except Exception:  # noqa: BLE001 - absolute last resort
                return Evidence()


EXTRACTOR = OoxmlExtractor()
