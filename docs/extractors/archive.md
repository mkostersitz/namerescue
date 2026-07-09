# Archive extractor (WP-09)

Module: `namerescue/extractors/archive.py` · `types = {"zip", "7z", "rar"}`
· dependency: `py7zr` (already pinned/installed; no `rarfile`, no
`unrar.exe`).

**List-only.** Member content is never extracted to disk, and nested
archives are never recursed into (a zip-in-zip lists the outer member name
only). `identify` has already routed OOXML zips (docx/xlsx/pptx) away to
the `ooxml` extractor, so any `zip` reaching this module is a
generic/plain archive.

`extract(path, size)` receives no type id, so the concrete format (zip vs
7z vs rar4 vs rar5) is sniffed from the leading magic bytes, the same way
`identify.detect` does.

## Evidence strategy

In priority order (`_finalize` in the module):

1. **Archive comment — High.** Zip end-of-central-directory comment, when
   it decodes to ≥ 3 words of clean text. No rar comment support: RAR
   comments are stored compressed, and decoding them would require an
   actual decompressor — out of scope for a listing-only extractor.
2. **Single root directory — High.** Every non-junk member lives under one
   shared top-level path segment, and at least one member is actually
   nested under it (proof it is a directory, not a lone top-level file) →
   candidate is that segment's raw name (e.g. `photos-2019/...` →
   `"photos-2019"`).
3. **Prominent members — Medium.** Otherwise: top-level entries (files or
   directories) ranked by aggregate size; candidate is
   `"archive {n1} {n2} {n3}"` from the top three stems.
4. **Descriptor — Low.** Always appended as a lower-priority fallback
   candidate: `"archive {n} files {size}MB"`. This guarantees at least one
   candidate whenever the archive's magic was recognized at all, even for
   otherwise-unparseable input.

`fields` always carries `member_count`, `total_uncompressed`, `root_dirs`,
`comment`, and `top_members` (top 10 by size, `"name (bytes)"` each) so the
report can show them regardless of which candidate won.

Junk members (`__MACOSX`, `.DS_Store`, `Thumbs.db`, at any path depth) are
excluded from every candidate-building step but still counted in
`member_count`/`total_uncompressed`.

## Implementation notes

- **zip** — stdlib `zipfile` for the intact-central-directory path (library
  IO is exempt from the manual read caps below — central directories are
  small). On `BadZipFile` (truncated central directory, the classic
  recovered-zip failure) falls back to scanning the first 8 MB for local
  file header signatures (`PK\x03\x04`) to reconstruct a partial listing.
  This path always sets `damaged=True`, even when zero headers are
  recoverable (in which case only the Low descriptor is emitted).
- **7z** — `py7zr`'s `SevenZipFile.list()` for listing only; it parses
  headers without decompressing member content. The real file list lives
  at the *end* of a 7z stream, so a truncated file almost always fails to
  parse at all; any open/parse failure (`Bad7zFile`, encrypted headers,
  etc.) is treated as `damaged=True` with an empty member listing. A
  valid-but-empty 7z, by contrast, parses fine and is *not* marked damaged.
- **rar** — no `rarfile`, no shelling out to `unrar.exe`. A hand-rolled
  block-header walk over the first 8 MB understands just enough of RAR4
  (`Rar!\x1a\x07\x00`) and RAR5 (`Rar!\x1a\x07\x01\x00`) framing to pull
  file names + uncompressed sizes from `FILE_HEAD` blocks (RAR4:
  `HEAD_TYPE=0x74`; RAR5: `HeaderType=2`, vint-encoded fields). Every field
  read is bounds-checked against the loaded buffer; a block that would read
  past it stops the walk and marks `damaged=True` — unless the file is
  larger than the 8 MB we loaded, in which case stopping at the cap alone
  is not treated as evidence of corruption. RAR comment blocks and
  encrypted headers are not decoded (no decompressor available); they
  simply yield fewer/no names, never a crash.
- **Caps** — 8 MB head reads for all manual (non-library) parsing paths
  (zip salvage scan, rar block walk). No tail reads are used: both salvage
  strategies are sequential from offset 0, so a 1 MB tail window would not
  recover additional names for either format.
- Candidates are ordered strongest-first (`candidates[0]` is always the
  primary pick); the Low-band descriptor is always appended after it as a
  secondary fallback, harmless since `propose` picks the max-confidence
  candidate regardless of order.

## Tests

`tests/extractors/test_archive.py`, fixtures in the local, non-shared
`tests/extractors/_archive_fixtures.py` (built at runtime with `zipfile` /
`py7zr` / hand-rolled RAR4 and RAR5 block bytes; nothing committed as a
binary blob, everything well under 50 KB, RAR generation seeded and
deterministic). Covers: single-root-dir zip → High; zip comment → High;
zip with truncated central directory but intact local headers → Medium
partial listing with `damaged=True`; flat-member 7z → Medium
prominent-members candidate; single-root 7z → High; hand-built RAR4
archive → names listed with no `unrar`/`rarfile` involved; hand-built RAR5
archive → names listed; nested zip-in-zip → outer member list only, inner
content never surfaces anywhere in the evidence; 60%-truncation for
zip/7z/rar4 → no crash; magic byte + random-data garbage for
zip/7z/rar4/rar5 → no crash; empty file → no crash; missing file → no
crash; the Low-band descriptor candidate is always present as a fallback.
