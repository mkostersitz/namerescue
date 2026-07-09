# Legacy Office & RTF extractor (WP-02)

Module: `namerescue/extractors/legacy_office.py` · `types = {"doc", "xls",
"ppt", "rtf"}` · dependency: `olefile` (pure Python; pinned in
`requirements.txt`).

## Evidence strategy

1. **OLE `SummaryInformation` — High.** doc/xls/ppt are all OLE (CFBF)
   compound files. `olefile.OleFileIO.get_metadata()` parses the
   `\x05SummaryInformation` (Title, Author, Subject, created date) and
   `\x05DocumentSummaryInformation` (Company, Category) streams. Empty
   strings are treated as absent.
   - Title + created → `"{created:%Y-%m-%d} {title}"`, source
     `ole-summary-title-created`.
   - Title alone → the title, source `ole-summary-title`.
   - Created alone (no usable title) → `"{created:%Y-%m-%d}"`, Medium,
     source `ole-summary-created`.
2. **Content scrape — Medium/Low.** Only tried via the well-known stream for
   each subtype (found by name, not by declared type — `extract()` never
   receives one):
   - **doc**: `WordDocument` stream, decoded both as UTF-16LE and cp1252;
     the first run of ≥ 4 "printable" characters containing ≥ 3 words is
     taken from whichever decoding has the higher printable-character ratio
     (source `doc-first-line`). Not a FIB parser — this is why the fixture
     pads with zero bytes at the front to stand in for the FIB header the
     real code never looks at.
   - **xls**: `Workbook` stream, signature-scanned for BOUNDSHEET (`0x0085`)
     BIFF records; sheet names matching `Sheet\d*` (case-insensitive,
     default Excel names) are skipped; the rest are joined with `, ` (source
     `xls-boundsheet`).
   - **ppt**: `PowerPoint Document` stream, signature-scanned for
     `TextCharsAtom` (`0x0FA0`, UTF-16LE) / `TextBytesAtom` (`0x0FA8`,
     cp1252) records; first ≥ 3-word text (source `ppt-text-atom`).
   - All three share `_first_wordy_line` / `_printable_ratio`: a run is
     Medium if ≥ 90 % of its characters are alphanumeric or common
     punctuation, else Low; runs below 60 % are discarded outright.
3. **RTF (not OLE) — High/Medium.** `{\info{\title ...}}` → High, source
   `rtf-info-title`. Otherwise, control words/hex escapes/braces are
   stripped from the first 8 MB and the first ≥ 3-word run is taken exactly
   like the doc/xls/ppt content scrape (source `rtf-first-line`).
4. **Damaged OLE salvage — High, `damaged=True`.** If the normal
   `olefile`-based read produces no title *and* no created date — either
   because `olefile` rejected the container outright, or because it opened
   but the directory/FAT metadata needed to resolve
   `\x05SummaryInformation` is gone (the realistic shape of disk-recovery
   damage: allocation tables die before file *content* does) — the raw file
   bytes are scanned for the MS-OLEPS property-set signature (`FE FF 00
   00`) and the property set is hand-parsed directly out of the bytes at
   that offset, entirely independent of the OLE directory/FAT structures.
   Only Title (property id 2, `VT_LPSTR`) and created (property id 12,
   `VT_FILETIME`) are salvaged this way.

## Implementation notes

- Read caps: every stream this module reads itself (`WordDocument`/
  `Workbook`/`PowerPoint Document`, RTF body, the damaged-OLE raw scan) is
  bounded to 8 MB; the whole-file read used for RTF/salvage is capped at
  16 MB. `olefile`'s own directory/FAT navigation on the open file handle is
  not additionally re-bounded — it performs bounded seeks, not a full-file
  read.
- BIFF/PPT record scanning is signature scanning (record header + declared
  length, skip if it doesn't fit), never a structural parse of the whole
  stream; each loop terminates within a bounded number of iterations because
  the read position is always non-decreasing and capped by the (already
  capped) stream length — no risk of quadratic blowup on hostile input.
- `extract()` never receives a declared type: dispatch between "RTF" and
  "OLE family" is by magic bytes (`{\rtf` vs the CFBF signature
  `D0 CF 11 E0 A1 B1 1A E1`), and doc/xls/ppt are distinguished only by
  which well-known stream name is present, not by an extension hint.
- `olefile.get_metadata()` returns string properties as raw `bytes`, not
  `str` (no built-in codepage-aware decode); `_clean_str` decodes with
  cp1252 (best-effort, `errors="replace"`) and normalizes empty/whitespace
  to `None`.

## Tests

`tests/extractors/test_legacy_office.py`, fixtures in the local, non-shared
`tests/extractors/_legacy_office_fixtures.py`. Building a real OLE (CFBF)
container needs a *writer*, and `olefile` can only read/patch-in-place, so
the fixture module hand-assembles a minimal, spec-conformant compound file
(one FAT sector, one directory sector, one data-sector range per stream;
every stream padded to ≥ 4096 bytes so it's always FAT-allocated and no
MiniFAT needs implementing) — verified against `olefile.OleFileIO` while
developing it. All fixtures are deterministic and under 50 KB.

Covers: OLE doc with Title="Quarterly report" + created 2018-05-01 → High
`2018-05-01 Quarterly report`; empty title + created → Medium
date-only candidate; RTF `{\info{\title ...}}` → High; RTF body-only →
Medium first line; xls BOUNDSHEET names → Medium candidate (default
`SheetN` names excluded); ppt `TextCharsAtom` → candidate; doc
`WordDocument` content scrape → candidate when no title metadata; corrupt
OLE (FAT sector *and* directory sector zeroed, stream data sectors intact)
→ salvage recovers the title, `damaged=True`; 60 %-truncated doc/xls/rtf →
no crash; OLE/RTF magic header + random bytes → no crash; empty file → no
crash; missing file → no crash; unrelated random binary → no crash, no
candidates.
