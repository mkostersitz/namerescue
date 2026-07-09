# WP-02 — Extractor: legacy Office & RTF (doc, xls, ppt, rtf)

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

Module: `namerescue/extractors/legacy_office.py` ·
`types = {"doc","xls","ppt","rtf"}`

### Evidence strategy

1. **OLE SummaryInformation (High)** — use `olefile` (pure Python, pin it)
   to read the `\x05SummaryInformation` stream: PIDSI_TITLE, PIDSI_AUTHOR,
   PIDSI_CREATE_DTM, PIDSI_SUBJECT; and `\x05DocumentSummaryInformation`
   for Company/Category. Title+created → High
   `"{created:%Y-%m-%d} {title}"`. Treat template defaults and empty
   strings as absent.
2. **Content scrape (Medium/Low)**
   - doc: locate the `WordDocument` stream; without fully parsing the FIB,
     decode the piece of the text stream that is plain (try cp1252 and
     UTF-16LE, choose by printable ratio) and take the first line with
     ≥ 3 words → Medium if clean, Low if noisy.
   - xls: `Workbook` stream → scan BIFF records for BOUNDSHEET (0x0085) to
     get sheet names (skip `Sheet1…`) → Medium; optionally first SST
     strings → Low.
   - ppt: `PowerPoint Document` stream → scan for TextCharsAtom
     (UTF-16LE) / TextBytesAtom records; first ≥ 3-word text → Medium.
   - rtf: not OLE — parse the header group for `{\info{\title …}}` → High;
     else strip control words from the first 32 KB and take the first
     ≥ 3-word text line → Medium.
3. **Damaged OLE** — if `olefile` rejects the file, scan for the sector
   containing `\x05SummaryInformation` directly (property-set magic
   `FE FF 00 00`) and attempt a tolerant property parse; `damaged=True`.

### Implementation notes

- Deps: `olefile` only; everything else stdlib. BIFF/PPT record scanning
  is signature-scanning, not full format parsing — keep it that way.
- Read caps: 8 MB per stream, 16 MB per file total.
- These formats are old; expect codepage text. Decode best-effort with
  `errors="replace"` and drop replacement-char-heavy results.
- Fixture note: building real OLE containers is nontrivial — construct
  minimal valid OLE fixtures with `olefile`'s test-style raw sector
  assembly or check in a tiny (< 50 KB) fixture built once by a generator
  script using `pywin32` **only in the generator, never in the extractor**
  (generator may also just emit pre-computed byte arrays).

### Package-specific acceptance criteria

- OLE doc fixture with Title="Quarterly report", created 2018-05-01 →
  High `2018-05-01 Quarterly report`.
- RTF with `{\info{\title Meeting notes}}` → High.
- RTF without info group but body text → Medium first-line candidate.
- xls fixture with BOUNDSHEET names → Medium candidate containing them.
- Corrupt OLE (FAT sector zeroed) with intact SummaryInformation bytes →
  salvage yields title, `damaged=True`.
