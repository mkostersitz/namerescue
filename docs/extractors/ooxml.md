# Modern Office / OOXML extractor (WP-01)

Module: `namerescue/extractors/ooxml.py` · `types = {"docx", "xlsx", "pptx"}`
· dependencies: none (stdlib `zipfile`, `xml.etree.ElementTree`, `zlib`,
`struct` only).

## Evidence strategy

1. **Core properties — High.** `docProps/core.xml` (`dc:title`,
   `dc:creator`, `dcterms:created`, `dcterms:modified`) and `docProps/app.xml`
   (`Company`, `TitlesOfParts`). Template-default titles (`Document1`,
   `Presentation1`, `Book1`, `Sheet1`, `Slide 1`, …, matched case-insensitively
   with an optional trailing number) are treated as absent.
   - Title + `created` → `"{created:%Y-%m-%d} {title}"`, source
     `ooxml-core-title-date`.
   - Title alone → the title, source `ooxml-core-title`.
2. **Content-derived — Medium.** Only the subtype matching the package's
   own content parts is tried (detected by which of `word/document.xml`,
   `xl/workbook.xml`, `ppt/presentation.xml` is present):
   - **docx**: first `w:p` whose `w:pStyle` is `Heading1`/`Title` (source
     `ooxml-docx-heading`, slightly above the Medium floor); else the first
     paragraph with ≥ 3 words (`ooxml-docx-first-paragraph`).
   - **xlsx**: named sheets (default `Sheet1`, `Sheet2`, … skipped) joined
     with `, ` (`ooxml-xlsx-sheets`, field `sheets`); separately, the first
     row of `xl/worksheets/sheet1.xml` if it looks like a header (> 50 % of
     non-blank cells are non-numeric), resolved through
     `xl/sharedStrings.xml` for shared-string cells (`ooxml-xlsx-header-row`,
     field `header_row`).
   - **pptx**: text of the title placeholder (`p:ph type="title"` or
     `"ctrTitle"`) on `ppt/slides/slide1.xml` (`ooxml-pptx-title`, field
     `slide_title`).
3. **Salvage — High/Medium, `damaged=True`.** Used whenever `zipfile`
   refuses to open the archive (damaged/truncated central directory — the
   central directory is always at the *end* of a ZIP, so a truncated tail is
   the single most common form of OOXML damage in recovered files, and
   leaves early members fully intact). Scans the raw bytes for
   `PK\x03\x04` local-file-header signatures, matches the embedded filename
   against known target members, and inflates them directly
   (`zlib.decompressobj(-15)`, raw deflate — works incrementally on
   truncated input without raising). Tries `docProps/core.xml` first
   (source `ooxml-salvage-core-title[-date]`); if no title was recovered,
   falls back to whichever content part is found (`word/document.xml` →
   heading/first-paragraph, `ppt/slides/slide1.xml` → title, or
   `xl/workbook.xml` → named sheets), each with an `ooxml-salvage-*` source.

## Implementation notes

- XML namespaces vary by producer; every match is by **local** (unprefixed)
  tag/attribute name, never a hardcoded namespace URI.
- Content parts are stream-parsed with `ET.iterparse` rather than
  `ET.fromstring`: a truncated part still yields every complete element that
  preceded the cut instead of failing outright. `docProps/core.xml` /
  `app.xml` use `ET.fromstring` first (small, whole-document parse) and fall
  back to a permissive regex over the raw bytes if that raises
  `ParseError` — this is what lets salvage mode recover a title from a
  partially-inflated `core.xml`.
- Caps: 4 MB total inflated/read bytes per `extract()` call (`_Budget`,
  shared across every part read so no single part can starve the others —
  an earlier version of this budget accidentally charged the full 2 MB cap
  per read regardless of actual size and starved later parts after two
  reads; fixed to charge actual bytes consumed), 2 MB per individual part,
  16 MB raw-byte scan window for salvage mode.
- Never uses `python-docx` / `openpyxl`: both are strict parsers that raise
  on exactly the damaged files this tool targets.
- Known simplification: the xlsx header-row heuristic and salvage's
  "first content part" both assume the first sheet/slide is named
  `sheet1.xml` / `slide1.xml` (true for the overwhelming majority of real
  producers, and always true for python's own `zipfile`/Office writers);
  a package with sheets renumbered by hand is not specially handled.

## Tests

`tests/extractors/test_ooxml.py`, fixtures in the local, non-shared
`tests/extractors/_ooxml_fixtures.py` (built at runtime with stdlib
`zipfile`; nothing committed as a binary blob, all under 50 KB). Covers:
title+created → High with formatted date; title alone → High; empty title
with a Heading1 → Medium from the heading; no title/heading → Medium from
first paragraph; named xlsx sheets → candidate + `sheets` field; default
sheet names excluded; xlsx header row → candidate + `header_row` field;
pptx title placeholder → Medium; template-default titles (docx/pptx/xlsx)
never appear in candidates; 30 %-tail-truncated docx → salvage recovers the
core-properties title with `damaged=True`; 60 %-truncated file → no crash;
ZIP magic header + random bytes → no crash; empty file → no crash; missing
file → no crash.
