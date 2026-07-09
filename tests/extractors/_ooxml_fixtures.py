"""Private, code-generated OOXML fixture builders for ``test_ooxml.py``.

Deliberately separate from ``tests/fixtures/make_fixtures.py`` (shared
across work packages) to avoid concurrent-edit conflicts; owned entirely by
the ooxml extractor tests. Everything here is built at runtime from stdlib
primitives, deterministic (seeded where random bytes are needed), and each
fixture stays well under 50 KB.
"""

from __future__ import annotations

import random
import zipfile
from pathlib import Path

# --------------------------------------------------------------------------
# Shared XML templates (namespaces mimic real Office producers; local-name
# matching in the extractor means exact prefixes don't matter).
# --------------------------------------------------------------------------

_XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def _core_xml(
    title: str | None, creator: str | None, created: str | None, modified: str | None
) -> str:
    body = []
    if title is not None:
        body.append(f"<dc:title>{title}</dc:title>")
    if creator is not None:
        body.append(f"<dc:creator>{creator}</dc:creator>")
    if created is not None:
        body.append(f'<dcterms:created xsi:type="dcterms:W3CDTF">{created}</dcterms:created>')
    if modified is not None:
        body.append(f'<dcterms:modified xsi:type="dcterms:W3CDTF">{modified}</dcterms:modified>')
    return (
        _XML_DECL
        + '<cp:coreProperties '
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        + "".join(body)
        + "</cp:coreProperties>"
    )


def _app_xml(company: str | None) -> str:
    body = f"<Company>{company}</Company>" if company else ""
    return (
        _XML_DECL
        + '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/'
        'extended-properties">' + body + "</Properties>"
    )


def _content_types(overrides: list[str]) -> str:
    parts = [
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        *overrides,
    ]
    return (
        _XML_DECL
        + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        + "".join(parts)
        + "</Types>"
    )


# --------------------------------------------------------------------------
# docx
# --------------------------------------------------------------------------


def _document_xml(heading: str | None, paragraph: str | None, filler_paragraphs: int) -> str:
    parts = []
    if heading is not None:
        parts.append(
            '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
            f"<w:r><w:t>{heading}</w:t></w:r></w:p>"
        )
    if paragraph is not None:
        parts.append(f"<w:p><w:r><w:t>{paragraph}</w:t></w:r></w:p>")
    filler = (
        "<w:p><w:r><w:t>Recovered filler content padding the document body.</w:t></w:r></w:p>"
    )
    parts.extend([filler] * filler_paragraphs)
    return (
        _XML_DECL
        + '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>" + "".join(parts) + "</w:body></w:document>"
    )


def make_docx(
    path: str | Path,
    *,
    title: str | None = None,
    creator: str | None = None,
    created: str | None = None,
    modified: str | None = None,
    company: str | None = None,
    heading: str | None = None,
    paragraph: str | None = "A short recovered paragraph with several words in it.",
    filler_paragraphs: int = 0,
) -> Path:
    """Write a well-formed .docx-shaped ZIP.

    Member write order matters for the truncated-tail tests: docProps/core.xml
    is written early (right after [Content_Types].xml) so it survives even
    when a large fraction of the tail is dropped, mirroring how truncated
    recovered files behave (central directory is always the very end).
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    overrides = [
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument'
        '.wordprocessingml.document.main+xml"/>'
    ]
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _content_types(overrides))
        if title is not None or creator is not None or created is not None:
            zf.writestr("docProps/core.xml", _core_xml(title, creator, created, modified))
        if company is not None:
            zf.writestr("docProps/app.xml", _app_xml(company))
        zf.writestr(
            "word/document.xml", _document_xml(heading, paragraph, filler_paragraphs)
        )
    return p


# --------------------------------------------------------------------------
# xlsx
# --------------------------------------------------------------------------


def _workbook_xml(sheet_names: tuple[str, ...]) -> str:
    sheets = "".join(
        f'<sheet name="{name}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
        for i, name in enumerate(sheet_names)
    )
    return (
        _XML_DECL
        + '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{sheets}</sheets></workbook>"
    )


def _shared_strings_xml(strings: list[str]) -> str:
    items = "".join(f"<si><t>{s}</t></si>" for s in strings)
    return (
        _XML_DECL
        + '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        f'count="{len(strings)}" uniqueCount="{len(strings)}">' + items + "</sst>"
    )


def _sheet1_xml(header: list[str] | None, numeric_row: list[str] | None) -> str:
    rows = []
    if header is not None:
        cells = "".join(
            f'<c r="{chr(65 + i)}1" t="s"><v>{i}</v></c>' for i in range(len(header))
        )
        rows.append(f'<row r="1">{cells}</row>')
    if numeric_row is not None:
        cells = "".join(
            f'<c r="{chr(65 + i)}2"><v>{v}</v></c>' for i, v in enumerate(numeric_row)
        )
        rows.append(f'<row r="2">{cells}</row>')
    return (
        _XML_DECL
        + '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>" + "".join(rows) + "</sheetData></worksheet>"
    )


def make_xlsx(
    path: str | Path,
    *,
    title: str | None = None,
    created: str | None = None,
    sheet_names: tuple[str, ...] = ("Sheet1",),
    header: list[str] | None = None,
    numeric_row: list[str] | None = None,
    filler_rows: int = 0,
) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    overrides = [
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument'
        '.spreadsheetml.sheet.main+xml"/>'
    ]
    strings = list(header) if header else []
    sheet_xml = _sheet1_xml(header, numeric_row)
    if filler_rows:
        pad = "".join(
            f'<row r="{3 + i}"><c r="A{3 + i}"><v>{i}</v></c></row>' for i in range(filler_rows)
        )
        sheet_xml = sheet_xml.replace("</sheetData>", pad + "</sheetData>")
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _content_types(overrides))
        if title is not None or created is not None:
            zf.writestr("docProps/core.xml", _core_xml(title, None, created, None))
        zf.writestr("xl/workbook.xml", _workbook_xml(sheet_names))
        if strings:
            zf.writestr("xl/sharedStrings.xml", _shared_strings_xml(strings))
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return p


# --------------------------------------------------------------------------
# pptx
# --------------------------------------------------------------------------

_PRESENTATION_XML = (
    _XML_DECL
    + '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
)


def _slide1_xml(slide_title: str | None) -> str:
    if slide_title is None:
        return (
            _XML_DECL
            + '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            "<p:cSld><p:spTree/></p:cSld></p:sld>"
        )
    return (
        _XML_DECL
        + '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        "<p:cSld><p:spTree><p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"Title 1\"/>"
        "<p:cNvSpPr><a:spLocks noGrp=\"1\"/></p:cNvSpPr>"
        '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
        f"<p:txBody><a:p><a:r><a:t>{slide_title}</a:t></a:r></a:p></p:txBody>"
        "</p:sp></p:spTree></p:cSld></p:sld>"
    )


def make_pptx(
    path: str | Path,
    *,
    title: str | None = None,
    created: str | None = None,
    slide_title: str | None = None,
) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    overrides = [
        '<Override PartName="/ppt/presentation.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument'
        '.presentationml.presentation.main+xml"/>'
    ]
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _content_types(overrides))
        if title is not None or created is not None:
            zf.writestr("docProps/core.xml", _core_xml(title, None, created, None))
        zf.writestr("ppt/presentation.xml", _PRESENTATION_XML)
        zf.writestr("ppt/slides/slide1.xml", _slide1_xml(slide_title))
    return p


# --------------------------------------------------------------------------
# Damage helpers
# --------------------------------------------------------------------------


def truncated_copy(src: str | Path, dest: str | Path, keep_fraction: float) -> Path:
    """Write a copy of ``src`` keeping only the first ``keep_fraction`` of bytes."""
    s = Path(src)
    d = Path(dest)
    d.parent.mkdir(parents=True, exist_ok=True)
    data = s.read_bytes()
    keep = int(len(data) * keep_fraction)
    d.write_bytes(data[:keep])
    return d


def make_magic_header_random(path: str | Path, n: int = 2048, seed: int = 4242) -> Path:
    """Write a correct ZIP local-file-header magic followed by deterministic
    random bytes that do not form any recognizable member (structural
    corruption test: no crash expected, no candidates required)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    tail = bytearray(rng.randbytes(n))
    p.write_bytes(b"PK\x03\x04" + bytes(tail))
    return p


def make_empty(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"")
    return p
