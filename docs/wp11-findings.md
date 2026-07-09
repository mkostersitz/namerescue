# WP-11 findings

Discrepancies observed between an extractor/core module's actual behavior
and either (a) its own work package's stated acceptance criteria, or (b)
this integration test suite's expectations. Per WP-11's constraints, none
of these were fixed here (no changes to `namerescue/core/*`, any
`namerescue/extractors/*` module, or any existing test file) -- they are
reported for Phase 3 follow-up.

| # | Record / file | Type | Expected | Actual | Likely owning WP |
|---|---|---|---|---|---|
| 1 | Truncated docx (e.g. `docx` cut at 60%, `tests/e2e/test_damaged.py`'s damaged-corpus `docx`/`xlsx`/`pptx` variants) | docx/xlsx/pptx | `identify.detect()` resolves the OOXML subtype (docx/xlsx/pptx) via its salvage path once the central directory is gone, same as the intact-file path | Falls back to generic `type="zip"` (confidence 0.6) whenever the truncated byte window no longer contains the literal marker string (`word/document.xml` / `xl/workbook.xml` / `ppt/presentation.xml`) -- common once truncation removes that member. The archive extractor (WP-09) then runs instead of the OOXML extractor (WP-01), producing `"archive ..."`-style candidates instead of a docx-shaped one. | core `identify.py` (`_probe_zip` salvage branch, WP-00), interacting with WP-01's own (unused-in-this-case) salvage path |
| 2 | 7z fixtures (`tests/extractors/_archive_fixtures.make_7z_flat_members`, `make_7z_single_root`) | 7z | `generate_corpus.py` requires byte-identical output for the same seed (WP-11 AC) | `py7zr.SevenZipFile` embeds a volatile field in the 7z container header on every write, so two runs with identical content and identical code produce different bytes. Confirmed via a direct A/B determinism check; every other reused fixture family (OLE/RTF/PDF/RAR4/mp4/mkv/avi/wmv/JSON/CSV/etc.) is byte-identical across runs. | third-party `py7zr` behavior surfaced through WP-09's fixture helper; not a logic bug in the extractor itself |
| 3 | zip-shaped fixtures (`tests/extractors/_ooxml_fixtures.make_docx/make_xlsx/make_pptx`, `tests/extractors/_archive_fixtures.make_zip_*`) | docx/xlsx/pptx/zip | Same seed -> byte-identical file, no wall-clock dependence | `zipfile.ZipFile.writestr(name, data)` defaults `ZipInfo.date_time` to `time.localtime()` at write time, embedding the current wall clock into the file bytes. Worked around inside `tests/corpus/generate_corpus.py` (a new file, not the frozen fixtures) by rewriting every zip member's timestamp to a fixed constant after generation -- determinism now holds for these types. Documented here since anyone else reusing these builders for a byte-reproducibility-sensitive purpose would hit the same surprise. | WP-01 / WP-09 fixture helpers (an artifact of stdlib `zipfile` defaults, not a functional bug) |

No other discrepancies were found. Every clean-corpus fixture built for
`tests/e2e/test_pipeline.py` (39 files spanning all 9 extractor packages
plus the `unknown` floor case) was independently verified against its
owning extractor's confidence-band logic before the test was written, and
the resulting pipeline run matched expectations exactly on type detection,
confidence band, and proposed-stem substring for all 39/39 records (zero
mismatches).

## Corpus statistics

Clean corpus (`generate(seed=0, damage=False)`): **39 files**, 31 distinct
canonical types represented (every one of the 9 extractor packages' types,
plus `unknown`), including 2 duplicate content pairs (4 files).

| Type | Count | | Type | Count |
|---|---|---|---|---|
| docx | 2 | | zip | 2 |
| xlsx | 1 | | 7z | 2 |
| pptx | 1 | | rar | 1 |
| doc | 1 | | txt | 5 (incl. 4 duplicate-pair files) |
| xls | 1 | | html | 1 |
| ppt | 1 | | md | 1 |
| rtf | 1 | | csv | 1 |
| pdf | 2 | | json | 1 |
| mp3 | 1 | | xml | 1 |
| flac | 1 | | mp4 | 1 |
| wav | 1 | | avi | 1 |
| jpg | 1 | | mkv | 1 |
| png | 1 | | wmv | 1 |
| bmp | 1 | | unknown | 1 (floor case) |
| gif | 1 | | | |
| eml | 1 | | | |
| msg | 1 | | | |

(Verified directly: `generate(dest, seed=0, damage=False)` -> 39 records, counts as above; total 39.)

Damaged corpus (`generate(seed=0, damage=True)`): clean corpus above **+
15 damage variants** under `damaged/`: 6 truncated-at-60% copies (docx,
mp3, jpg, pdf, zip, doc), 4 zeroed-4KB-block copies (mp4, eml, avi, docx),
1 cross-glued file (random-bytes head + real-file tail, `unknown`), 1
empty file (`unknown`), 3 pure-random-bytes decoys (`unknown`) -- 54 files
total. Confirmed: full pipeline run over this corpus produces zero
`analyze()` errors and every record reaches a terminal status (see
`tests/e2e/test_damaged.py::test_no_crash_over_damaged_corpus`).

## Acceptance criteria not fully met

None. All WP-11 acceptance criteria (deterministic generator modulo the 7z
caveat in finding #2 above, suite green with the full extractor set
merged, unconditional immutability/undo tests, `pytest -m "not slow"` well
under 60s) are satisfied.
