# WP-07 — Extractor: email (eml, msg)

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

Module: `namerescue/extractors/email_msg.py` · `types = {"eml","msg"}`

(PST/OST mailbox stores are **out of scope** — they are containers needing
their own export pipeline, not a rename target.)

### Evidence strategy

Target shape: `"{date:%Y-%m-%d} {from_display_or_addr} - {subject}"`.

1. **eml (RFC 5322)** — stdlib `email` with `policy=default` on the first
   512 KB: `Date`, `From`, `Subject` (decode RFC 2047 encoded-words).
   All three → High .92; subject+date → High .87; subject only →
   Medium .6. Normalize From to display name, else the addr local-part.
   Subject cleanup: collapse `Re:`/`Fw:`/`AW:`/`SV:` chains to a single
   `Re` prefix; strip mailing-list `[tags]` only when the remainder is
   non-empty.
2. **Tolerant header scrape (Medium, damaged)** — if `email` parsing
   fails or headers are mid-file (recovery tools often glue fragments):
   regex-scan the first 512 KB for `^Subject:`, `^Date:`, `^From:` lines
   (multiline, tolerant of mangled line endings), take the first coherent
   cluster; `damaged=True`.
3. **msg (OLE)** — via `extract-msg` (pin) OR direct `olefile` property
   streams if extract-msg proves heavy: subject
   (`__substg1.0_0037001F`, UTF-16LE), sender name (`0C1A001F`), client
   submit time (`00390040`, FILETIME). Same candidate shapes/bands as eml.
   If OLE is damaged, scan raw bytes for the UTF-16LE subject property
   stream pattern; `damaged=True`.

### Implementation notes

- Deps: stdlib `email` for eml; `extract-msg` + `olefile` for msg (choose
  one path, justify in the docs note; olefile-direct keeps deps smaller
  and is preferred if subject/sender/date extraction proves reliable).
- Caps: 512 KB head read for eml; msg property streams are tiny — 4 MB cap.
- Date parsing: `email.utils.parsedate_to_datetime`, fall back to a
  regex for `\d{1,2} \w{3} \d{4}`; FILETIME = 100 ns ticks since 1601.
- Fields: `date from from_addr to subject`.

### Package-specific acceptance criteria

- Generated eml with Date/From/Subject (incl. an RFC 2047 UTF-8 subject)
  → High .92, encoded-words decoded.
- `Re: Re: RE: Budget` → subject candidate `Re Budget` (single prefix).
- eml with 10 KB of binary garbage before the headers → Medium scrape,
  `damaged=True`.
- Generated msg fixture (olefile-buildable or byte-array fixture) with
  subject+sender+submit time → High.
- eml missing Date → subject-based candidate still emitted.
