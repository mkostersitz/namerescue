# WP-11 — Integration corpus & end-to-end tests

Cross-cutting package. The **corpus generator** part can start as soon as
WP-00 is merged (it depends only on the schema and CLI); the **E2E
assertion** part runs against whichever extractors have merged — write it
to skip types whose extractor is absent, so it stays green throughout
Phase 2 and tightens automatically as extractors land.

## Shared context

NameRescue (repo `C:\data\apps\recovery`, spec `docs/SPEC.md`, plan
`docs/PLAN.md`) proposes filenames for files recovered from a damaged
disk. Pipeline: `scan → identify → analyze → propose → apply/undo`,
inventory in JSONL, plan in CSV, journal in JSONL. Safety invariants:
sources read-only, dry-run default, journaled undo, nothing deleted.
Baseline rules: Python 3.13 Windows, pytest, ruff clean, no repo binaries
> 50 KB, no copyrighted content, do not modify `namerescue/core/` or other
WPs' extractors — file findings as bug reports (a `docs/wp11-findings.md`
list) instead of fixing foreign code.

## Deliverables

### 1. Corpus generator — `tests/corpus/generate_corpus.py`

CLI: `python -m tests.corpus.generate_corpus <DEST> [--seed N] [--damage]`
(deterministic from seed). Builds a realistic recovered-disk simulation:

- ≥ 12 file types drawn from the extractor WPs' fixture generators
  (import and reuse `tests/fixtures/make_fixtures.py` builders — extend
  that module where a builder is missing rather than duplicating).
- **Random names, wrong extensions**: `FILE0001.CHK`, `recovered_0417`,
  `f81A3C.dll` (a docx inside), etc. Ground truth recorded to
  `<DEST>/../truth.jsonl`: `{"path", "true_type", "expected_stem_contains",
  "expected_band"}`.
- Duplicates: several identical-content pairs under different names.
- `--damage` variant: per type, truncated-at-60 % copies, zeroed 4 KB
  blocks at random offsets, cross-glued files (head of one + tail of
  another), empty files, and pure-random-bytes decoys.

### 2. E2E test suite — `tests/e2e/test_pipeline.py`

Against a generated clean corpus (small: ~60 files, built in tmpdir):

- **Full-run test**: scan→identify→analyze→propose; assert against
  truth.jsonl: type accuracy 100 % on clean corpus; for each present
  extractor, expected band reached and `expected_stem_contains` satisfied.
- **Immutability test (the big one)**: sha256 every source file before and
  after the entire pipeline **including apply --mode copy and undo**;
  assert identical. Also assert mtimes unchanged.
- **Apply/undo round-trip**: apply in rename mode on a copy of the corpus,
  assert plan executed, then undo, assert the original tree restored
  exactly (names + hashes).
- **Duplicate handling**: duplicate pairs → exactly one proposed rename,
  partner has `duplicate_of` + `skipped`.
- **Collision handling**: two crafted files that must propose the same
  name → ` (2)` suffix present, no overwrite.

Against the damaged corpus:

- **No-crash guarantee**: full pipeline exits with code 0 or 2, never 1,
  no traceback in `log.jsonl` marked unhandled.
- **Salvage floor**: every damaged-but-headed file still gets *some*
  proposal (floor name at minimum); decoys land in `unknown` without
  candidates.
- **Truncation matrix**: for each type with a merged extractor,
  parametrized truncation at 90/60/30/10 % → no crash at any level.

### 3. Performance smoke — `tests/e2e/test_perf_smoke.py` (marked `slow`)

- 5 000-file generated corpus (tiny files): full pipeline < 3 min;
  `propose` alone on a synthetic 100k-record inventory < 60 s (SPEC §9.4).

### 4. Findings log — `docs/wp11-findings.md`

Table of every discrepancy found (record id, type, expected vs actual,
owning WP). This is the input for Phase 3 follow-up tasks.

## Acceptance criteria

- `generate_corpus.py` deterministic: same seed → byte-identical tree.
- Suite green with only WP-00 merged (all extractor assertions skipped),
  and stays green as each extractor lands (verify by running with the
  current state of the repo).
- Immutability and undo tests are unconditional (never skipped).
- `pytest -m "not slow"` completes < 60 s.
