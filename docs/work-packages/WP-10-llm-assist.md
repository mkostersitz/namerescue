# WP-10 — Optional: LLM naming assist for low-confidence documents

**Status: optional — build only after Phase 4 pilot shows a large
"needs manual review" bucket of text-bearing documents.** Requires all of
Phase 2 merged.

## Shared context

NameRescue (repo `C:\data\apps\recovery`, spec in `docs/SPEC.md`) proposes
filenames for files recovered from a damaged disk. Extractors emit ranked
`NameCandidate`s; files whose best candidate is Low/floor band end up in a
manual-review bucket. This package adds an **opt-in enrichment stage** that
sends a small content excerpt to an LLM and asks for a title.

This WP deliberately breaks one baseline rule — "no network" — and
therefore is fenced off:

- New subcommand `python -m namerescue assist --work <WORK_DIR>
  [--types …] [--max-files N] [--band low|floor]` — **never runs as part
  of `analyze`**; the user invokes it explicitly.
- Requires `ANTHROPIC_API_KEY` in the environment; refuse to start without
  it and print what will be sent (excerpt size, file count) before
  proceeding (`--yes` to skip the prompt).
- **Privacy line in bold in the CLI help and docs:** excerpts of the
  user's recovered files leave the machine. Default `--max-files 500`.

## Scope

Module: `namerescue/extractors/llm_assist.py` (not a registry extractor —
it is invoked by the new `assist` stage in `namerescue/core/assist.py`;
this WP MAY add that one core file, the sole exception to the
no-core-changes rule, and must touch nothing else in core besides wiring
the subcommand in `cli.py`).

Behavior:

1. Select inventory records: text-bearing types
   (`txt csv html md json xml docx doc pdf rtf eml`) whose best candidate
   confidence < 0.5 (configurable band).
2. Build an excerpt: the extractor already stored text-ish evidence; if
   insufficient, re-read the file's first 4 KB of decodable text.
3. Call the Anthropic Messages API (official `anthropic` Python SDK,
   pinned; model id read from `config.toml` key `assist.model` — set the
   shipped default by consulting the current Anthropic docs at
   implementation time, choosing the cheapest current small model).
   Prompt: return STRICT JSON `{"title": str, "date": "YYYY-MM-DD"|null,
   "confidence": "high"|"medium"|"low", "language": str}` describing a
   filename-worthy title for the excerpt. Use max_tokens ≤ 200,
   temperature 0.
4. Map to a `NameCandidate` with source `llm-assist` and confidence capped
   at **0.8** (never outranks real authored metadata; an LLM title is a
   guess, band Medium at best). Append to the record's candidates; set a
   record flag `assisted=true`.
5. Re-run `propose` to pick up new candidates (document this in help text).
6. Batching, retry with backoff on 429/5xx, resumable (skip
   already-assisted records), cost estimate printed up-front
   (files × excerpt tokens).

## Acceptance criteria

- Unit tests mock the SDK client (no live API in tests): selection filter,
  JSON-response parsing incl. malformed responses (→ skip record, log),
  confidence cap, resume-skip behavior.
- `assist` on a work dir with no qualifying records exits 0 with a clear
  message.
- Without `ANTHROPIC_API_KEY`: exit 1 with actionable message; no crash.
- README section documenting the privacy trade-off and the exact data sent.
