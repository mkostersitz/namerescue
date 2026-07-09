# WP-00 — Core framework & CLI

**Blocking work package: everything else depends on this.**
Repo: `C:\data\apps\recovery`. Read `docs/SPEC.md` in full before starting —
this brief summarizes it but SPEC.md is authoritative.

## Mission

Build the NameRescue pipeline skeleton: a Python 3.13 package
`namerescue/` runnable as `python -m namerescue`, implementing the five
pipeline stages, the extractor plugin system, the proposer/sanitizer,
transactional apply/undo, and the HTML report. Deliver one reference
extractor (`text.py` minimal version, txt only) so the pipeline runs
end-to-end. (WP-08 later replaces it with the full text extractor.)

## Context

Files restored from a damaged disk have random names and unreliable
extensions. Later work packages add per-type extractors; your job is the
machine they plug into. Safety invariants (non-negotiable): sources opened
read-only; dry-run default; journaled, undoable renames; nothing deleted or
overwritten; per-file errors never abort a run.

## Deliverables

```
namerescue/__init__.py  __main__.py  cli.py
namerescue/core/plugin.py      # the frozen contract (below, verbatim)
namerescue/core/types.py       # canonical type ids + magic/structure detection tables
namerescue/core/inventory.py   # JSONL inventory read/write, record dataclass, resume logic
namerescue/core/scan.py        # walk + sha256 (1 MB chunks) + record creation
namerescue/core/identify.py    # puremagic + structure probes (ZIP→OOXML, OLE subtypes)
namerescue/core/registry.py    # auto-discover EXTRACTOR objects in namerescue/extractors/
namerescue/core/analyze.py     # run extractors: catch-all, 30 s timeout, damaged/error capture
namerescue/core/sanitize.py    # Windows-safe name sanitizer (SPEC §4.6)
namerescue/core/propose.py     # templates from config.toml, candidate selection, collisions, dupes
namerescue/core/apply.py       # plan.csv reader, journal (append+fsync before op), rename/copy, undo
namerescue/core/report.py      # self-contained report.html (no CDN assets)
namerescue/core/config.py      # config.default.toml loading/merging
namerescue/core/log.py         # JSONL log + stderr progress (every 500 files)
namerescue/extractors/text.py  # reference extractor: txt — first meaningful line, ≤64 chars, Low band
config.default.toml            # per-type name templates (put sensible defaults for all SPEC §5 types)
requirements.txt               # pinned: puremagic, pytest; nothing else unless justified
tests/core/…                   # see acceptance criteria
tests/fixtures/make_fixtures.py  # helper others will extend; makes a small mixed tree for E2E
```

## Plugin contract (freeze this exactly in `namerescue/core/plugin.py`)

```python
from dataclasses import dataclass, field

@dataclass
class NameCandidate:
    name: str            # proposed stem, NO extension, NOT sanitized
    confidence: float    # 0.0-1.0; bands: high .85+, medium .5+, low .15+
    source: str          # provenance, e.g. "id3-artist-title"

@dataclass
class Evidence:
    fields: dict[str, str] = field(default_factory=dict)
    candidates: list[NameCandidate] = field(default_factory=list)
    damaged: bool = False

class Extractor:
    types: set[str] = set()
    def extract(self, path: str, size: int) -> Evidence:
        raise NotImplementedError
```

Registry convention: each module in `namerescue/extractors/` exposes
module-level `EXTRACTOR`. `analyze` dispatches by `record.type ∈
extractor.types`, wraps calls in try/except + timeout, records `error` on
exception and floor-status otherwise.

## CLI (SPEC §4.1, verbatim)

```
python -m namerescue scan     <SRC_DIR> --work <WORK_DIR> [--min-size N] [--limit N]
python -m namerescue identify --work <WORK_DIR> [--force] [--limit N]
python -m namerescue analyze  --work <WORK_DIR> [--types a,b] [--force] [--limit N] [--workers N]
python -m namerescue propose  --work <WORK_DIR> [--out plan.csv]
python -m namerescue apply    --plan <plan.csv> [--mode rename|copy] [--dest DIR] [--yes]
python -m namerescue undo     --journal <journal.jsonl> [--yes]
python -m namerescue report   --work <WORK_DIR> [--out report.html]
```

Key behaviors: inventory record schema per SPEC §4.2 (keep field names
exactly); stages resumable by `status`; `apply` confirms unless `--yes`,
journals with fsync **before** each op, resumes after crash; `undo` replays
reverse and refuses to overwrite; floor-name generation
(`{type} {date} {id8}`) when no candidates; duplicate sha256 → later
records `duplicate_of` + `skipped`; exit codes 0/1/2 per SPEC §6.

## Identification details

- `puremagic` first; then structure probes: ZIP → inspect member names
  (`word/document.xml`→docx, `xl/workbook.xml`→xlsx, `ppt/presentation.xml`→pptx,
  else zip); OLE header `D0 CF 11 E0` → olefile stream probe
  (`WordDocument`→doc, `Workbook`/`Book`→xls, `PowerPoint Document`→ppt,
  `__properties_version1.0`/message streams→msg); `%PDF`→pdf even if header
  offset ≤1 KB into file (recovery tools prepend garbage); ID3/`ÿû`
  sync→mp3; RIFF subtype (`AVI `→avi, `WAVE`→wav); EBML→mkv; `ftyp` brand→mp4/m4a/mov/heic;
  UTF-8/BOM/printable-ratio probe → txt family (defer html/csv/json/xml
  splitting to simple sniffs: leading `<`, delimiter counts, `{`/`[`).
- Truncated files: probes must tolerate short reads. Structure probe result
  outranks puremagic; disagreement lowers `id_confidence` to 0.6.

## Rules

- Windows 11 + Python 3.13 target; pure-Python deps only in this WP.
- No network access anywhere in the package.
- Type hints throughout; `ruff` clean (line length 100); stdlib `argparse`.
- Do not implement other extractors — later WPs own those files.

## Acceptance criteria

1. E2E smoke test: `make_fixtures.py` builds a tree (txt files + a fake
   docx-zip + random-bytes files), then scan→identify→analyze→propose→
   apply(`--mode copy`)→undo runs green; undo restores original names;
   source hashes unchanged (verified in test).
2. Sanitizer unit tests: illegal chars, reserved names, 240-char cap,
   unicode NFC, trailing dots/spaces — all covered.
3. Collision suite: two files proposing the same name → ` (2)` suffix;
   same-hash files → `duplicate_of`/`skipped`.
4. Crash-resume test: kill apply after N journal lines (simulate), re-run,
   verify no double-rename and complete result.
5. Contract conformance test `tests/core/test_contract_all_extractors.py`
   that iterates every discovered extractor and asserts: has `types`,
   `extract` returns `Evidence` on an empty temp file without raising.
   (Later WPs' extractors get checked by the same test automatically.)
6. `identify` correctly types: docx-zip, plain zip, OLE doc, pdf with 512
   bytes of leading garbage, mp3 with ID3v2 header, txt, random bytes →
   `unknown`. Fixture-generated, all < 50 KB.
7. `report.html` opens standalone, includes totals by type, proposals
   table with filter/sort, duplicates/unknown/error sections.
