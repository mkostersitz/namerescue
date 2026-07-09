# NameRescue — filename recovery toolkit

Files restored from a damaged hard disk arrive with mostly random names
(e.g. `F0012345.CHK`, `recovered_00417.bin`, `~XR3K2.tmp`). This project
builds a set of tools that inspect each file's **content**, determine its
true type, and propose a meaningful filename derived from embedded
metadata and content heuristics — safely, reviewably, and reversibly.

## Documents

| Document | Purpose |
|---|---|
| [USAGE.md](USAGE.md) | How to run the tool: install, pipeline walkthrough, CLI reference, config |
| [docs/SPEC.md](docs/SPEC.md) | Full specification: goals, architecture, interfaces, invariants |
| [docs/PLAN.md](docs/PLAN.md) | Development plan: work-package breakdown, dependency order, parallelization |
| [docs/work-packages/](docs/work-packages/) | One self-contained brief per work package — feed each to an independent agent |

## How to use this repo with agents

1. **WP-00 (core framework) must be completed first.** It defines the CLI,
   the pipeline, and the extractor plugin contract everything else builds on.
2. Every other work package (WP-01 … WP-11) is **independent** and can be
   assigned to a separate agent in parallel. Each brief contains everything
   the agent needs: context, the plugin contract, required libraries,
   fixture requirements, and acceptance criteria.
3. Agents deliver one extractor module + tests per package into
   `namerescue/extractors/` and `tests/`.

## Safety invariants (non-negotiable, restated in every brief)

- Source files are opened **read-only**; the tool never modifies file content.
- **Dry-run is the default.** Renames only happen via an explicit `apply`
  step driven by a reviewable plan file.
- Every applied rename is journaled and reversible via `undo`.
- Nothing is ever deleted or overwritten; name collisions get suffixes.
- Corrupt/truncated input is *expected*, not exceptional — extractors must
  degrade gracefully, never crash the pipeline.
