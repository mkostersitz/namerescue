# NameRescue — Specification

Version 1.0 · 2026-07-08 · Status: approved for implementation

## 1. Problem statement

Files are being restored from a damaged hard disk onto another drive.
Recovery software assigns mostly random names (`FILE0001.CHK`,
`recovered_00417`, `f1234567.docx`) and frequently wrong or missing
extensions. The user needs tooling that, for every supported file type,
inspects the file **content** and derives a meaningful filename — e.g.
`2019-03-12 Board minutes.docx`, `Pink Floyd - Wish You Were Here - 03 -
Have a Cigar.mp3`, `2021-07 Holiday Crete IMG 4711.jpg`.

Constraints that shape the design:

- **Extensions cannot be trusted.** True type must be detected from magic
  bytes / structure.
- **Files may be damaged.** Truncated, partially overwritten, or
  cross-linked content is normal. Extraction must be best-effort and
  crash-proof.
- **Volume is large** (tens of thousands of files, multi-GB media).
  Processing must stream, bound memory, and be resumable.
- **Renaming is sensitive.** The user must be able to review proposals
  before anything changes, and to undo afterwards.

## 2. Goals / non-goals

### Goals
1. Identify each file's true type from content.
2. Per type, extract naming evidence (metadata fields, embedded titles,
   content excerpts) and produce ranked filename candidates with a
   confidence score and provenance.
3. Produce a human-reviewable rename plan; apply it transactionally with a
   journal; support full undo.
4. Correct wrong/missing extensions as part of the proposed name.
5. Detect exact duplicates (same content hash) and flag rather than rename.
6. Be extensible: adding a new file type = dropping in one plugin module.

### Non-goals
- Repairing damaged files.
- Recovering data from the disk itself (that is the recovery software's job).
- Semantic organization into folder hierarchies (a possible later phase;
  the manifest schema reserves a `suggested_dir` field but no tool writes it in v1).
- A GUI application (an HTML *report* is in scope; an interactive app is not).

## 3. Platform and stack

- **OS:** Windows 11 (must also run on POSIX; no hard Windows dependencies).
- **Language:** Python **3.13** (available on the target machine as `py` / `python`).
- **CLI:** stdlib `argparse` (keep dependency surface small).
- **Type identification:** `puremagic` (pure Python — no libmagic DLL
  needed on Windows) plus a small custom sniffer layer for formats
  puremagic distinguishes poorly (OOXML vs generic ZIP, OLE subtypes).
- **Per-type libraries** are named in each work package; all pinned in
  `requirements.txt`.
- **Packaging:** plain package `namerescue/` runnable as
  `python -m namerescue …`. No install step required beyond
  `pip install -r requirements.txt`.

## 4. Architecture

Pipeline of five stages, each a CLI subcommand, each reading/writing the
shared **inventory database** (JSONL file, one record per source file).
Stages are re-runnable and resumable; a stage skips records it has already
processed unless `--force`.

```
scan ──► identify ──► analyze ──► propose ──► apply ──► (undo)
                  (extractor plugins)          │
                                               └─ journal.jsonl
```

### 4.1 CLI surface

```
python -m namerescue scan     <SRC_DIR> --work <WORK_DIR> [--min-size N] [--include-ext ...]
python -m namerescue identify --work <WORK_DIR> [--force]
python -m namerescue analyze  --work <WORK_DIR> [--types docx,pdf,...] [--force]
python -m namerescue propose  --work <WORK_DIR> [--template-file config.toml] [--out plan.csv]
python -m namerescue apply    --plan <WORK_DIR>/plan.csv [--mode rename|copy] [--dest DIR] [--yes]
python -m namerescue undo     --journal <WORK_DIR>/journal.jsonl [--yes]
python -m namerescue report   --work <WORK_DIR> [--out report.html]
```

- `<WORK_DIR>` holds `inventory.jsonl`, `plan.csv`, `journal.jsonl`,
  `report.html`, and `config.toml`. It must live **outside** the source tree.
- `apply --mode copy --dest DIR` copies with new names instead of renaming
  in place (safest mode; default is `rename`).
- `apply` without `--yes` prints a summary and asks for confirmation.

### 4.2 Inventory record schema (JSONL)

One JSON object per line. Stages add fields; earlier fields are never
mutated except `status`.

```jsonc
{
  "id": "a1b2c3d4",              // first 8 hex of sha256 — stable record key
  "src": "E:/restore/FILE0417.CHK",
  "size": 1048576,
  "mtime": "2019-03-12T14:02:11", // filesystem mtime (may be recovery-time; still recorded)
  "sha256": "a1b2c3d4…",          // full hash, computed during scan
  // -- identify stage --
  "type": "docx",                 // canonical type id (see 4.4), or "unknown"
  "mime": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "ext": ".docx",                 // correct extension for the detected type
  "id_confidence": 0.99,
  // -- analyze stage --
  "evidence": { "title": "Board minutes", "author": "J. Smith",
                 "created": "2019-03-12", "…": "extractor-specific" },
  "candidates": [
    { "name": "2019-03-12 Board minutes", "confidence": 0.92,
      "source": "ooxml-core-title+created" },
    { "name": "Board minutes March 2019 draft", "confidence": 0.55,
      "source": "first-heading" }
  ],
  "damaged": false,               // extractor hit corruption but recovered partial data
  "error": null,                  // fatal extraction error message, if any
  // -- propose stage --
  "proposed": "2019-03-12 Board minutes.docx",
  "duplicate_of": null,           // id of canonical copy when sha256 matches another record
  "status": "proposed"            // scanned|identified|analyzed|proposed|applied|skipped|error
}
```

### 4.3 Extractor plugin contract

Every file-type work package delivers one module in
`namerescue/extractors/` implementing this interface (defined once in
`namerescue/core/plugin.py`, delivered by WP-00):

```python
# namerescue/core/plugin.py  (authoritative copy lives in code, not this doc)
from dataclasses import dataclass, field

@dataclass
class NameCandidate:
    name: str            # proposed stem, NO extension, NOT yet sanitized
    confidence: float    # 0.0–1.0, see 4.5 scoring bands
    source: str          # machine-readable provenance, e.g. "id3-artist-title"

@dataclass
class Evidence:
    fields: dict[str, str] = field(default_factory=dict)  # raw extracted metadata
    candidates: list[NameCandidate] = field(default_factory=list)
    damaged: bool = False   # set True when data was recovered despite corruption

class Extractor:
    types: set[str]          # canonical type ids this extractor handles, e.g. {"docx","xlsx","pptx"}
    def extract(self, path: str, size: int) -> Evidence: ...
```

Rules every extractor MUST obey:

1. **Read-only.** Open with `"rb"`; never write, never touch mtime.
2. **Never raise** out of `extract()`. Catch everything; on total failure
   return an empty `Evidence` (the core records `error` from logs) —
   partial success returns whatever was salvaged with `damaged=True`.
3. **Bound memory.** Never read an unbounded whole file into RAM. Cap
   reads (e.g. first/last N MB) unless the format demands otherwise;
   document the cap in the module docstring.
4. **Bound time.** No network. Avoid quadratic parsing on attacker-shaped
   (i.e. corrupt) input. The core additionally wraps each call in a
   configurable timeout (default 30 s) — but do not rely on it.
5. **At least one candidate whenever anything usable was found**, even if
   confidence is low. Zero candidates means "nothing usable".
6. **Candidates are raw text.** No filesystem sanitization, no extension —
   the core's sanitizer/proposer owns that (single implementation).
7. Register via the module-level `EXTRACTOR = MyExtractor()` convention;
   the core auto-discovers all modules in `namerescue/extractors/`.

### 4.4 Canonical type ids

`identify` maps every file to one canonical id (extensible enum in
`namerescue/core/types.py`): `docx xlsx pptx doc xls ppt rtf pdf mp3 flac
m4a ogg wav wma jpg png gif tiff heic bmp webp mp4 mkv avi mov wmv eml msg
txt csv html md json xml zip 7z rar unknown`. Detection is magic-byte
first, structure-probe second (e.g. ZIP containing
`word/document.xml` → `docx`; OLE with `WordDocument` stream → `doc`).

### 4.5 Confidence scoring bands (uniform across extractors)

| Band | Range | Meaning | Example source |
|---|---|---|---|
| High | 0.85–1.0 | Explicit authored metadata | ID3 title+artist, OOXML core title, EXIF date+camera |
| Medium | 0.5–0.84 | Derived from content structure | First heading of a doc, email subject line parsed from damaged MIME, PDF first-page headline |
| Low | 0.15–0.49 | Weak content heuristics | First non-blank text line, dominant words |
| Floor | — | (generated by core, not extractors) | `docx 2019-03-12 a1b2c3d4` from type+date+id |

The proposer picks the highest-confidence candidate; ties broken by
declaration order. Files with only floor-level names are grouped in the
report as "needs manual review".

### 4.6 Proposer: templates, sanitization, collisions

- **Templates** per type in `config.toml`, using evidence fields, e.g.
  `mp3 = "{artist} - {album} - {track:02d} - {title}"`. When a template
  field is missing the proposer falls back to the extractor's candidate
  name verbatim. Default config delivered by WP-00 with sensible
  per-type templates.
- **Sanitizer** (single core implementation): strip Windows-illegal chars
  `<>:"/\|?*` and control chars, collapse whitespace, trim leading/trailing
  dots+spaces, refuse reserved device names (`CON`, `PRN`, `AUX`, `NUL`,
  `COM1-9`, `LPT1-9`), cap the stem so the full destination path stays
  under 240 chars, normalize unicode to NFC.
- **Collisions** within the plan or with existing files: append ` (2)`,
  ` (3)`, …. Exact-duplicate content (same sha256) is *not* renamed twice:
  later records get `duplicate_of` and status `skipped`, listed in the report.

### 4.7 Apply and undo

- `apply` reads `plan.csv` (columns: `id, src, proposed, action`) — the
  user may edit this file in a spreadsheet before applying; edited
  proposals are re-sanitized on load and rows with `action=skip` are skipped.
- Before each rename/copy, append a journal line
  `{"id", "src", "dest", "op", "ts"}` and fsync; then perform the
  operation. Crash mid-apply ⇒ re-running `apply` resumes; `undo` replays
  the journal in reverse.
- `undo` refuses to overwrite: if the original path is now occupied it
  reports and skips that entry.

### 4.8 Report

`report` renders a single self-contained `report.html`: totals by type,
confidence histogram, table of all proposals (src → proposed, confidence,
source, damaged flag) with client-side filter/sort, and sections for
duplicates, unknowns, and errors. No external CDN assets.

## 5. Per-type naming strategies (summary)

Authoritative detail lives in each work package; this table is the map.

| WP | Types | Primary evidence | Fallbacks |
|---|---|---|---|
| 01 | docx xlsx pptx | OOXML core properties (title, creator, created) | docx: first heading/paragraph; xlsx: sheet names + first header row; pptx: first slide title. Raw-ZIP salvage when the library chokes |
| 02 | doc xls ppt rtf | OLE SummaryInformation (title, author, create time) | WordDocument text scrape for first line; RTF `\title` group then first text run |
| 03 | pdf | XMP/DocInfo Title+CreationDate | First-page text: largest-font line / first heading-like line |
| 04 | mp3 flac m4a ogg wav wma | Tags: artist/album/track/title (ID3v2, Vorbis, MP4 atoms) | ID3v1 tail; duration+bitrate descriptor |
| 05 | jpg png gif tiff heic bmp webp | EXIF DateTimeOriginal + camera model; PNG tEXt title | Dimensions + filesystem date descriptor |
| 06 | mp4 mkv avi mov wmv | Container title metadata (moov udta, Matroska SegmentTitle, RIFF INAM) | Duration + resolution + codec descriptor |
| 07 | eml msg | Date + From + Subject headers | Tolerant header scrape of damaged MIME |
| 08 | txt csv html md json xml | html `<title>`; md first `#` heading; csv header row; json/xml root keys | First meaningful text line; encoding-detected |
| 09 | zip 7z rar | Archive comment; single-root-dir name; most prominent member names | Member count + total size descriptor |
| 10 | (cross-cutting, optional) | LLM naming assist for low-confidence text documents | — |
| 11 | (cross-cutting) | Corpus generator + integration tests | — |

## 6. Error handling & observability

- Structured logging (`logging`, JSON lines to `<WORK_DIR>/log.jsonl`,
  human format to stderr). Every extractor failure logs `id`, type,
  exception, and is recorded on the inventory record as `error`.
- Exit codes: 0 success, 1 fatal, 2 completed-with-errors (some records
  errored). Never abort a whole run because individual files failed.
- `--limit N` on every stage for smoke-testing on a subset.
- Progress to stderr every 500 files (count, rate, ETA).

## 7. Performance targets

- `scan` (incl. sha256): ≥ 100 MB/s on SSD, streaming 1 MB chunks.
- `analyze`: ≥ 20 files/s on mixed small documents; media metadata reads
  must not read whole files (tags live in bounded head/tail regions).
- Whole pipeline resumable at record granularity; re-runs skip completed work.
- Optional `--workers N` process pool for analyze (default 1; correctness first).

## 8. Testing requirements

- Every extractor ships with **generated fixtures** (tiny valid files built
  in-test or by `tests/fixtures/make_fixtures.py`) — no binary blobs > 50 KB
  in the repo, no copyrighted media.
- Mandatory per-extractor cases: (a) well-formed file → expected candidate
  and confidence band; (b) truncated file (cut at 60 %) → no crash,
  `damaged` or empty evidence; (c) random bytes with that type's magic
  header → no crash; (d) empty file → no crash.
- Core: sanitizer property tests, collision suite, apply/undo round-trip on
  a temp tree, crash-mid-apply resume test.
- `pytest`; all suites green under `python -m pytest` on Windows.

## 9. Acceptance criteria (project level)

1. End-to-end run over a mixed corpus (WP-11 generator) produces a plan
   where ≥ 90 % of metadata-bearing files get High-band names.
2. Zero modifications to any source file across the run (hash-verified by
   the WP-11 integration test).
3. `apply` then `undo` restores the exact original tree (name-level).
4. A 100k-record inventory completes `propose` in < 60 s.
5. Corrupt-corpus run (WP-11 truncated set) finishes with exit code 2 and
   no unhandled tracebacks.
