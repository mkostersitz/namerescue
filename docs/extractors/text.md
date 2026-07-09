# text extractor (`namerescue/extractors/text.py`)

Handles the text family: `txt`, `csv`, `html`, `md`, `json`, `xml`. Replaces
the WP-00 reference `txt`-only module (same module path, same `EXTRACTOR`
convention).

## Reading and decoding

- Reads at most the first **256 KB** of the file (`_READ_CAP`); never loads
  the whole file.
- Decoding order: BOM sniff (UTF-8/16/32, both endiannesses) → detection via
  `charset-normalizer` → UTF-8 with `errors="replace"` as the last resort.
  The chosen codec name is recorded in `fields["encoding"]`.
- If more than 10% of the decoded text is the U+FFFD replacement character,
  `Evidence.damaged = True`.
- The whole `extract()` body runs inside a catch-all: on any unexpected
  exception, whatever was salvaged so far is returned with `damaged = True`
  rather than raising or discarding partial evidence.

## Subtype dispatch

`extract(path, size)` is never told which of the six canonical types
`identify` assigned; it re-derives a subtype from content (regex-based, the
same spirit as `identify._sniff_text_subtype` but independent of it):
`<?xml`/`<html` declarations → xml/html, a leading `{`/`[` → json, YAML
front matter (`---` block) or an ATX/setext heading → md, a sniffed
consistent delimiter → csv, otherwise txt. If the chosen subtype's
extraction finds nothing usable, a generic first-wordy-line fallback
(`"<subtype>-fallback-line"`, Low band) is tried before giving up.

## Evidence by subtype

| Subtype | Signal | Band | `source` |
|---|---|---|---|
| html | non-generic `<title>` | High .85 | `html-title` |
| html | `<h1>` (title missing/generic) | Medium .6 | `html-h1` |
| html | first visible text line | Low .2 | `html-text` |
| md | YAML front-matter `title:` | High .85 | `md-front-matter-title` |
| md | first `#`/setext heading | Medium .7 | `md-heading` |
| md | first text line | Low .2 | `md-first-line` |
| csv | sniffed header row (`csv.Sniffer`, fallback delimiter counting) | Medium .55 | `csv-header` |
| json | top-level `title`/`name`/`project`/`description` value | Medium .55 | `json-title-value` |
| json | top-level object keys (no title-ish key) | Medium .55 | `json-keys` |
| json | array of objects, first element's keys | Medium .55 | `json-array-keys` |
| xml | root element + title-like child/attribute | Medium .55 | `xml-root-title` |
| xml | root element only | Low .25 | `xml-root` |
| txt | log-shaped (timestamp-prefixed lines) | Medium .5 | `txt-log` |
| txt | first line, ≥3 words, ≥60% alnum/space | Low .35 (Medium .5 if title-shaped) | `txt-first-line` |

`fields` also carries subtype-specific raw data used by proposer templates:
`encoding`, `html_title`, `front_matter_title`, `columns`/`delimiter`/
`approx_rows` (csv), `json_keys`, `xml_root`.

## JSON parsing note

JSON is **not** parsed with `json.loads`. A hand-rolled single-pass scanner
(`_scan_json_top_level`) tracks string/escape state and container depth to
find the top-level kind (`object`/`array`) and its key names. It stops
cleanly at end-of-input, so a file truncated mid-object still yields
whatever complete `"key":` pairs were seen before the cut — this is the
truncation-tolerance the acceptance criteria call for, without needing a
streaming JSON parser dependency.

## Log detection

A file is treated as log-shaped when ≥60% of its first 20 non-blank lines
start with a `YYYY-MM-DD[T ]HH:MM[:SS]` timestamp (optionally bracketed).
That skips the normal first-line-as-title heuristic and instead reports
`"log <first-timestamp>"` at Medium confidence.

## Caps and dependencies

- 256 KB decode window (`_READ_CAP`), 64-char stem clip (`_STEM_MAX`),
  8-key cap on JSON key harvesting (`_MAX_JSON_KEYS`).
- Only non-stdlib dependency: `charset-normalizer` (pinned in
  `requirements.txt`). Everything else (`re`, `csv`, `html`, `io`) is
  stdlib.
- Read-only (`open(path, "rb")`); never raises out of `extract()`.

## Tests

`tests/extractors/test_text.py` (fixtures in the local, private
`tests/extractors/_text_fixtures.py` — not the shared
`tests/fixtures/make_fixtures.py`). Covers: empty file, missing file,
60%-truncated html/json/csv/xml, "magic prefix + random bytes" for
json/html/xml/md/csv, the WP-00 compat `txt-first-line` shape, UTF-16LE BOM
decoding, log-shaped detection, and the package's per-subtype acceptance
criteria (html title band, md front-matter-vs-heading bands, csv
semicolon sniffing, json truncated-mid-object tolerance, xml root+title).
