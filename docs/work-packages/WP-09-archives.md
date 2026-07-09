# WP-09 — Extractor: archives (zip, 7z, rar)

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

Module: `namerescue/extractors/archive.py` · `types = {"zip","7z","rar"}`

**List-only. Never extract member content to disk; never recurse into
nested archives.** (The identify stage has already ruled out OOXML — a zip
reaching this extractor is a generic archive.)

### Evidence strategy

1. **Archive comment (High .85)** — zip end-of-central-directory comment,
   rar comment block — when ≥ 3 words of clean text.
2. **Single root directory (High .85)** — all members under one top-level
   dir (`myproject-1.2/…`) → candidate = that dir name. Extremely common
   for source/download archives.
3. **Prominent members (Medium .55)** — else: top-level member names,
   ranked by size; candidate `"archive {name1} {name2} {name3}"` (stems
   only, skip junk names like `__MACOSX`, `.DS_Store`, `Thumbs.db`).
   A README/index member's first line may substitute if clearly titled.
4. **Descriptor (Low .2)** — `"archive {n} files {total_size_mb}MB"`.
5. Fields: `member_count total_uncompressed root_dirs comment top_members`
   (top 10 with sizes) — the report shows these so the user can judge.

### Implementation notes

- zip: stdlib `zipfile` for listing; on `BadZipFile` (truncated central
  directory — the classic recovered-zip damage) fall back to scanning
  local file headers (`PK\x03\x04`) in the first 8 MB to reconstruct a
  partial listing; `damaged=True`.
- 7z: `py7zr` (pin) for listing only — or a minimal header parse (7z
  header at head, but the real file list is at the END and often lost;
  handle that as damaged descriptor case).
- rar: prefer a minimal pure-Python block-header walk for RAR4
  (`Rar!\x1a\x07\x00`) and RAR5 (`…\x01\x00`) filename records over the
  `rarfile` package (which shells out to unrar.exe — forbidden dependency).
  Listing names only is feasible without the decompressor for typical
  archives (encrypted-headers rar → descriptor only).
- Caps: 8 MB head + 1 MB tail reads in salvage paths; listing via
  libraries is fine (central directories are small).

### Package-specific acceptance criteria

- zip with single root dir `photos-2019/` → High candidate `photos-2019`.
- zip with comment → High from comment.
- zip with truncated central directory but ≥ 2 intact local headers →
  Medium partial-listing candidate, `damaged=True`.
- 7z fixture (py7zr-written) → member-based candidate.
- rar4 fixture (hand-built header blocks in generator — store-only entries
  suffice) → names listed without unrar present.
- Nested zip-in-zip → outer listed only, no recursion.
