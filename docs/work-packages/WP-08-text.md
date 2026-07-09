# WP-08 — Extractor: text formats (txt, csv, html, md, json, xml)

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

Module: `namerescue/extractors/text.py` ·
`types = {"txt","csv","html","md","json","xml"}`

**Note:** WP-00 shipped a minimal `text.py` (txt only) as the reference
plugin. You **replace** that module entirely — keep its module path and
`EXTRACTOR` convention; its tests are superseded by yours.

### Evidence strategy

Common first step: decode. Read first 256 KB; detect encoding with
`charset-normalizer` (pin) → BOM check first, then detector, `errors="replace"`
last resort. Record `encoding` in fields; heavy replacement-char ratio
(> 10 %) ⇒ `damaged=True`.

Per subtype:

- **html** — `<title>` text (regex or `html.parser`; tolerate unclosed
  tags) → High .85 when non-generic (reject "Untitled", "Index of /",
  bare domains); else first `<h1>` → Medium .6; else visible-text first
  line → Low.
- **md** — first `# heading` (or setext `===` underline) → Medium .7 (it's
  authored structure, but not formal metadata); YAML front-matter `title:`
  → High .85; else first text line → Low.
- **csv** — sniff delimiter (`csv.Sniffer` on the decoded head, fall back
  to counting `, ; \t |`). Header row (mostly non-numeric cells) → Medium
  .55 candidate `"table {col1} {col2} {col3}"` (first 3 short headers) and
  fields `columns`, `delimiter`, `approx_rows`.
- **json** — `json.loads` of the head (or `raise_on_error`-tolerant
  incremental parse). Top-level keys, or common title-ish keys
  (`title name project description`) → Medium .55; array-of-objects →
  `"data {keys of first object}"`.
- **xml** — root element local name + a `title`-like child/attribute →
  Medium .55; namespace-stripped.
- **txt** — first line with ≥ 3 words and ≥ 60 % alphanumeric ratio,
  clipped at 64 chars on a word boundary → Low .35 (bump to Medium .5 if
  the line looks like a title: short, no trailing punctuation, next line
  blank). Skip log-like files (timestamps at start of most lines) →
  descriptor `"log {first_ts}"` instead.

### Implementation notes

- Deps: `charset-normalizer` only; everything else stdlib.
- Caps: 256 KB decode window; never load full file.
- All parsing tolerant: html/json/xml heads are routinely truncated
  mid-tag — regex-first approaches beat strict parsers here.

### Package-specific acceptance criteria

- html with `<title>Annual Report 2020</title>` → High.
- md with front-matter title vs `#` heading → .85 vs .7 respectively.
- csv `Name;Amount;Date` semicolon-sniffed → Medium with columns field.
- UTF-16LE txt with BOM → decoded, candidate produced, `encoding` field set.
- Log-shaped txt (50 lines each starting `2023-01-02 12:…`) → log
  descriptor, not a Low first-line name.
- json truncated mid-object → tolerant path still yields keys, no crash.
