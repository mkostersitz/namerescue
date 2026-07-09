# WP-01 — Extractor: modern Office (docx, xlsx, pptx)

## Shared context (all extractor WPs)

NameRescue (repo `C:\data\apps\recovery`, spec in `docs/SPEC.md`) proposes
meaningful filenames for files restored from a damaged disk. WP-00 (already
merged) provides the pipeline; you deliver **one extractor module** in
`namerescue/extractors/` implementing the frozen contract in
`namerescue/core/plugin.py` (module-level `EXTRACTOR = …`; `extract(path,
size) -> Evidence` with `NameCandidate(name, confidence, source)`).

Binding rules: **do not modify `namerescue/core/`** (if a core change seems
needed, stop and report); open files read-only (`"rb"`); never raise out of
`extract()` — corrupt input is the normal case, salvage what you can and
set `damaged=True`; bound memory and document your read caps; no network;
candidates are raw stems, no extension, no sanitization; confidence bands
High ≥ .85 (authored metadata), Medium ≥ .5 (content structure), Low ≥ .15
(weak heuristics).

Mandatory tests in `tests/extractors/test_<module>.py`, fixtures generated
by code (extend `tests/fixtures/make_fixtures.py`; no repo blobs > 50 KB,
no copyrighted content): (a) well-formed file → expected candidate + band;
(b) file truncated at 60 % → no crash; (c) correct magic header followed by
random bytes → no crash; (d) empty file → no crash. Done = `python -m
pytest` green on Windows/Python 3.13, `ruff` clean (line 100), pinned
`requirements.txt` additions, short `docs/extractors/<name>.md` note.

## This package

Module: `namerescue/extractors/ooxml.py` · `types = {"docx","xlsx","pptx"}`

### Evidence strategy (in priority order)

1. **Core properties** — `docProps/core.xml` inside the ZIP: `dc:title`,
   `dc:creator`, `dcterms:created`, `dcterms:modified`; also
   `docProps/app.xml` (`Company`, `TitlesOfParts`). Title + created date →
   High candidate `"{created:%Y-%m-%d} {title}"`; title alone → High.
   Beware: many real docs have empty or template titles ("Document1",
   "Presentation1", "Book1", "Slide 1") — treat those as absent.
2. **Content-derived (Medium)**
   - docx: first `w:p` styled Heading1/Title, else first paragraph with
     ≥ 3 words (`word/document.xml`, stream-parse, read ≤ 2 MB of it).
   - xlsx: workbook sheet names (skip default `Sheet1…`) joined, plus the
     first row of the first sheet if it looks like a header (mostly
     non-numeric strings); evidence field `sheets`.
   - pptx: title placeholder text of `ppt/slides/slide1.xml`.
3. **Salvage mode** — if `zipfile` refuses the archive (CRC/central
   directory damage): scan raw bytes for local-file-header signatures
   (`PK\x03\x04`), attempt per-member inflate of `docProps/core.xml` and
   the first content part; set `damaged=True`. This matters: recovered
   OOXML files are very often ZIPs with a truncated tail — the central
   directory is at the END, so intact members are still recoverable.

### Implementation notes

- Use stdlib `zipfile` + `xml.etree.ElementTree` (`iterparse` for big
  parts). Do **not** use python-docx/openpyxl — they are strict parsers and
  fail exactly on the damaged files we care about.
- XML namespaces vary by producer; match on local names.
- Cap: never inflate more than 4 MB total per file.
- Populate `Evidence.fields` with everything found (`title`, `creator`,
  `created`, `first_heading`, `sheets`, …) — the proposer's templates use them.

### Package-specific acceptance criteria

- Fixture docx/xlsx/pptx built via `zipfile` in the fixture generator with
  known core properties → High candidates with expected text.
- docx with empty title but a Heading1 → Medium candidate from heading.
- xlsx with named sheets `Budget 2023, Actuals` → sheets appear in a candidate.
- Truncated-tail docx (drop last 30 % of bytes) → salvage path yields the
  core-properties title with `damaged=True`.
- Template-default titles ("Document1" etc.) never appear in candidates.
