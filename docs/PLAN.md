# NameRescue — Development plan

Companion to [SPEC.md](SPEC.md). Work is cut into work packages (WPs) sized
for one independent agent each. Each WP has a self-contained brief in
[work-packages/](work-packages/) that can be pasted to an agent as-is.

## Dependency graph

```
WP-00 core framework  ──────────────┐  (blocking: everything depends on it)
        │                           │
        ├─► WP-01 OOXML office      │
        ├─► WP-02 legacy office/RTF │
        ├─► WP-03 PDF               ├─►  WP-11 integration corpus & E2E tests
        ├─► WP-04 audio             │        (starts fixture/corpus work in
        ├─► WP-05 images            │         parallel; E2E runs need WPs done)
        ├─► WP-06 video             │
        ├─► WP-07 email             │
        ├─► WP-08 text formats      │
        ├─► WP-09 archives          │
        └─► WP-10 LLM assist (optional, last)
```

## Phases

### Phase 1 — Foundation (serial)
- **WP-00 Core framework & CLI.** Scanner, identifier, plugin registry,
  proposer/sanitizer, apply/undo, report, config, logging. Includes the
  `txt` extractor as the reference plugin implementation.
- Gate: WP-00 acceptance tests green. Tag the plugin contract
  (`namerescue/core/plugin.py`) as frozen — later changes require updating
  every WP brief.

### Phase 2 — Extractors (fully parallel, one agent each)
- WP-01 … WP-09. No ordering between them; none may modify `namerescue/core/*`.
  If a core change seems necessary, the agent must stop and report instead.
- WP-11 corpus generator can start alongside (its fixture generator only
  depends on the schema, not on extractors).

Suggested priority if agents are limited (most value first for this
recovery scenario): **WP-01 (Office docs), WP-05 (photos), WP-04 (music),
WP-03 (PDF), WP-07 (email), WP-06 (video), WP-08, WP-02, WP-09.**

### Phase 3 — Hardening (serial-ish)
- **WP-11 integration & E2E** against the full extractor set; fixes routed
  back to owning extractors as small follow-up tasks.
- **WP-10 LLM naming assist (optional)** — only if low-confidence text
  documents remain a large bucket after real-corpus trials.

### Phase 4 — Real-data pilot (user-in-the-loop, not an agent WP)
1. Run `scan/identify/analyze/propose` on a **copy** of a real restored batch.
2. Review `report.html` and `plan.csv`; measure High-band coverage.
3. `apply --mode copy` first; verify; only then trust `rename` mode.
4. File follow-up tasks for systematic misses (new evidence sources,
   template tweaks) per extractor.

## Conventions binding on all agents

- Repo root: `C:\data\apps\recovery`. Layout:
  ```
  namerescue/
    __main__.py  cli.py
    core/        (WP-00 only: plugin.py types.py inventory.py identify.py
                  propose.py sanitize.py apply.py report.py config.py log.py)
    extractors/  (one module per WP: ooxml.py legacy_office.py pdf.py audio.py
                  image.py video.py email_msg.py text.py archive.py llm_assist.py)
  tests/
    core/  extractors/  fixtures/make_fixtures.py
  config.default.toml  requirements.txt  docs/
  ```
- Python 3.13, `pytest`, type hints everywhere, `ruff` clean (line length 100).
- Each WP = one branch `wp/<nn>-<slug>`, one deliverable set: extractor
  module, tests, fixture generators, `requirements.txt` additions (pinned),
  and a short `docs/extractors/<type>.md` note (evidence sources, caps,
  known limitations).
- Definition of done, every WP: module implements the frozen contract;
  the four mandatory corruption test cases (SPEC §8) pass; `python -m
  pytest tests/extractors/test_<name>.py` green on Windows; no changes
  outside the WP's allowed paths.

## Risks & mitigations

| Risk | Mitigation |
|---|---|
| Corrupt files crash parsers deep inside third-party libs | Contract rule 2 (catch-all) + core-level per-file timeout + mandatory truncation tests |
| Recovery tool gave files wrong sizes/cross-linked content — evidence contradicts type | `identify` structure-probe outranks magic bytes; low `id_confidence` routes to report's manual bucket |
| Wrong rename destroys the only copy of a name clue (original random name might encode source dir) | Journal keeps original path forever; report embeds src↔dest mapping; `--mode copy` for first runs |
| Library unavailable/broken on Windows py3.13 | Preferred + fallback library named in each brief; pure-Python choices favored |
| Agents drift on shared code | Core frozen after WP-00; extractors may not touch `core/`; contract violations fail CI-style test `tests/core/test_contract_all_extractors.py` |
