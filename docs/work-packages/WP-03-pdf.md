# WP-03 — Extractor: PDF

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

Module: `namerescue/extractors/pdf.py` · `types = {"pdf"}`

### Evidence strategy

1. **Document info / XMP (High)** — via `pypdf` (pure Python, pin it):
   DocInfo `/Title`, `/Author`, `/CreationDate` (parse the `D:YYYYMMDD…`
   form); XMP `dc:title` as fallback source for the same fields.
   Title+date → High `"{created:%Y-%m-%d} {title}"`. Discard junk titles:
   empty, "Untitled", "Microsoft Word - X.doc" → in that last pattern,
   *extract the inner `X` instead* (source `docinfo-title-msword-inner`,
   still High — it's the original filename!). Same for common
   printer-driver patterns ("PDFCreator", `*.pub`, `*.xls` wrappers).
2. **First-page text (Medium)** — extract page 1 text (`pypdf`), take the
   first line with ≥ 3 words and ≥ 60 % alphabetic chars; prefer a line
   that is short (< 90 chars) and followed by a blank/short line (headline
   shape). If page text extraction yields nothing (scanned PDF), skip — OCR
   is out of scope.
3. **Raw salvage (Low, damaged)** — if `pypdf` cannot open (broken xref is
   the classic recovered-PDF failure; xref sits at the END of the file):
   - `pypdf` in non-strict mode first; then
   - raw scan of the first 2 MB for `/Title (…)` or `/Title <hex>` in
     object streams (only works for uncompressed metadata objects) and for
     `D:` creation dates. Anything found → candidate with `damaged=True`.

### Implementation notes

- Deps: `pypdf` (pin latest). `strict=False`; wrap *every* pypdf call —
  it raises freely on malformed input.
- Handle leading garbage: `%PDF` may be up to 1 KB into the file (the
  identify stage already tolerates this; seek to the header before parsing).
- Caps: parse at most first 10 pages for text; 20 MB read cap; skip text
  extraction entirely for encrypted PDFs (still try DocInfo — often readable).
- Text extraction of dense pages can be slow — one page is usually enough;
  stop early once a Medium candidate is found.

### Package-specific acceptance criteria

- Generated PDF (build with pypdf writer in fixtures) with Title+
  CreationDate → High with formatted date.
- Title `Microsoft Word - Budget_2020.doc` → High candidate `Budget_2020`.
- PDF with no DocInfo but a headline-shaped first line → Medium.
- PDF with last 40 % truncated (xref gone) but Title object in the intact
  head → salvage candidate, `damaged=True`.
- Encrypted-flag PDF → no crash; DocInfo used if readable.
