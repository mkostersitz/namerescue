# NameRescue — Usage Guide

NameRescue inspects the **content** of files restored from a damaged disk
and proposes meaningful filenames, based on embedded metadata (titles,
authors, dates, artists, EXIF data, etc.) and content heuristics. It never
guesses from the existing (usually random) filename or extension.

This guide covers day-to-day use of the tool. For the design rationale and
internals, see [docs/SPEC.md](docs/SPEC.md).

## Install

Requires Python 3.13 on Windows (also runs on POSIX).

```powershell
cd C:\data\apps\recovery
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

All commands below assume you run through this venv:

```powershell
$PY = ".\.venv\Scripts\python.exe"
```

## The pipeline

NameRescue works in five stages. Each stage is a subcommand, each is
resumable, and nothing renames a file until the explicit `apply` step:

```
scan → identify → analyze → propose → apply
                                          ↓
                                        undo
```

All state lives in a **work directory** (`--work`) that you choose —
keep it *outside* the folder you're recovering. It accumulates
`inventory.jsonl` (one record per file), `plan.csv` (the reviewable rename
plan), `journal.jsonl` (the undo log), `log.jsonl`, and `report.html`.

### 1. `scan` — inventory the source tree

```powershell
& $PY -m namerescue scan "E:\restored" --work "C:\namerescue-work"
```

Walks the source directory recursively, hashes every file (sha256,
streamed — safe for huge files), and records it in the inventory. Re-run
any time to pick up newly restored files; already-known files (by path)
are skipped.

Useful flags:
- `--min-size N` — skip files smaller than N bytes (filters out empty/junk fragments).
- `--include-ext ext1 ext2 ...` — only scan specific extensions.
- `--limit N` — cap the number of files scanned (handy for a first smoke test).

### 2. `identify` — detect the true file type

```powershell
& $PY -m namerescue identify --work "C:\namerescue-work"
```

Reads each file's content — magic bytes plus structural probes (a ZIP
containing `word/document.xml` is a `.docx`, an OLE file with a
`WordDocument` stream is a `.doc`, and so on) — and assigns a canonical
type, independent of whatever extension the recovery tool gave it.
Tolerant of truncated files and garbage bytes prepended before the real
header (common with recovered files).

- `--force` — re-identify files that already have a type (e.g. after an
  identification-logic upgrade).
- `--limit N` — cap the number processed.

### 3. `analyze` — extract naming evidence

```powershell
& $PY -m namerescue analyze --work "C:\namerescue-work"
```

Runs the type-appropriate extractor on each file: reads document titles,
ID3/Vorbis/MP4 audio tags, EXIF photo metadata, PDF DocInfo, email
headers, archive listings, etc., and produces one or more **name
candidates**, each with a confidence score:

| Band | Confidence | Meaning |
|---|---|---|
| High | ≥ 0.85 | Explicit authored metadata (document title, ID3 tag, EXIF date+camera) |
| Medium | ≥ 0.50 | Derived from content structure (first heading, sheet names) |
| Low | ≥ 0.15 | Weak heuristics (first text line) |
| *(floor)* | — | Nothing usable found; a generic name is generated later |

This is the slowest stage and the one most exposed to corrupt input —
every extractor is built to degrade gracefully (partial/no evidence)
rather than crash, and a per-file timeout guards against pathological
files. One file's problem never aborts the run.

- `--types docx,mp3,jpg` — only analyze specific types (useful to
  prioritize, e.g. photos and documents first).
- `--force` — re-analyze already-analyzed files (e.g. after tuning `config.toml`).
- `--limit N` — cap the number processed.

### 4. `propose` — build the rename plan

```powershell
& $PY -m namerescue propose --work "C:\namerescue-work"
```

For each analyzed file, picks the best name: a per-type template (see
[Configuration](#configuration) below) if all its fields are available,
otherwise the highest-confidence candidate, otherwise a generic fallback
name (`{type} {date} {id}`). Names are sanitized for the filesystem
(illegal characters removed, reserved device names avoided, length
capped), the correct extension is attached, and collisions get a `(2)`,
`(3)`, … suffix. **Exact-duplicate files** (identical content hash) are
only proposed once — the rest are marked as duplicates and left alone (or
quarantined, see [`dedupe`](#dedupe--find-exact-duplicates-read-only-optional)).

This writes `plan.csv` in the work directory — **open it in a
spreadsheet and review it before applying.** Columns: `id, src, proposed,
action, confidence, source, group, dest_dir, root`.

**Folder layout.** Files are not just renamed — they are sorted into
folders named after their detected type, with the original folder
structure kept underneath when it is known (relative to the directory you
scanned):

```
<base>/docx/recup_dir.1/2019/2019-03-12 Board minutes.docx
<base>/mov/2019-03-12 14.02.11 iPhone 12 Pro Live Photo.mov
<base>/unknown/random/IMG_0001.MOV.___
```

`<base>` is `--dest` for `apply --mode copy`, or the scanned root for
`--mode rename` (files are moved into the new sub-folders). The folder is
the `dest_dir` column (relative to the base) and is editable like any other
column; it is re-sanitized on apply and can never point outside the base.
If the scanned tree is flat (as for many recovery tools), there is simply
no structure underneath the type folder. Use `propose --flat` — or set
`[layout] group_by_type = false` / `keep_structure = false` in
`config.toml` — to keep files where they are / copy flat. `undo` also
removes the empty folders `apply` created. Plans from older versions (no
`dest_dir` column) behave as before.

- Edit `proposed` to change a name.
- Set `action` to `skip` on any row to leave that file untouched.
- `--out path.csv` — write the plan somewhere other than
  `<work>/plan.csv`.

### `dedupe` — find exact duplicates (read-only, optional)

```powershell
& $PY -m namerescue dedupe --work $WORK
```

Groups files with identical content (same sha256) and writes
`duplicates.csv` (`group, role, id, src, size, type, canonical_src`),
biggest wasted space first, then prints how many redundant files and how
much space that is. It works right after `scan` and **never moves or
deletes anything** — NameRescue has no delete operation at all.

For each group one copy is kept as the *canonical* one, chosen by (in
order): already filed by an earlier run; recognized type over unknown;
intact over damaged; most confident name evidence; **fewest trailing `(n)`
copy suffixes** (`IMG_0208.MOV` beats `IMG_0208(3)(2).MOV`); a
meaningful file name over a hash-like one; then path order.

How duplicates are handled through the pipeline:

- **`analyze`** extracts evidence once per group and shares it with the
  other copies (big time saver when most files are duplicates; turn off with
  `[dedupe] analyze_once = false`).
- **`propose`** names and sorts only the canonical copy. The rest are
  skipped (`--duplicates skip`, the default: not renamed, copied or moved),
  or with `propose --duplicates quarantine` they are named normally but
  filed under a `_duplicates/` folder (`[dedupe] folder`) — in `copy` mode
  that is `<dest>/_duplicates/<type>/…`, in `rename` mode
  `<scanned root>/_duplicates/…`. Review that folder and delete it yourself
  when satisfied; `undo` puts everything back. Switching the mode and
  re-running `propose` is fine.
- **`report`** lists each group: kept copy, number of extra copies,
  reclaimable space, and the redundant paths.

### 5. `report` — generate a browsable review page

```powershell
& $PY -m namerescue report --work "C:\namerescue-work"
```

Writes a single self-contained `report.html` (no external dependencies —
double-click to open in any browser) summarizing: file counts by type, a
confidence-band histogram, the full sortable/filterable proposals table,
and separate sections for duplicates, unrecognized files, and any
extraction errors. This is the recommended way to review a large batch
before committing to `apply`.

### 6. `apply` — execute the plan

```powershell
& $PY -m namerescue apply --plan "C:\namerescue-work\plan.csv" --mode copy --dest "E:\recovered-named"
```

**Recommended for your first run of any batch: `--mode copy`.** This
copies each file to `--dest` under its new name, leaving the originals in
place, completely untouched. Once you've spot-checked the results:

```powershell
& $PY -m namerescue apply --plan "C:\namerescue-work\plan.csv" --mode rename
```

`--mode rename` (the default) renames files in place. Either way:

- You'll be asked to confirm before anything happens, unless you pass `--yes`.
- Every operation is **journaled** (`journal.jsonl` in the same directory
  as `plan.csv`) *before* it happens, and fsync'd to disk. If the process
  is interrupted, re-running `apply` picks up exactly where it left off —
  nothing is double-renamed or lost.
- Nothing is ever overwritten. If a target name already exists, a `(2)`
  suffix (or higher) is used instead.
- **Copying again to a different `--dest` works**: "already done" is
  tracked per destination, so the same plan can be copied to as many
  destinations as you like. A copy does not change the inventory (the
  records stay `proposed`; only `--mode rename` marks them `applied`), so
  after improving the evidence or config you can simply re-run `propose`
  and `apply` again. `undo` reverses *every* journaled operation, including
  copies into earlier destinations.

### `undo` — reverse an apply

```powershell
& $PY -m namerescue undo --journal "C:\namerescue-work\journal.jsonl"
```

Replays the journal in reverse: renamed files go back to their original
names, copied files are removed (originals were never touched, so nothing
else to restore). Refuses to overwrite anything — if a target path is
occupied it reports and skips that entry rather than guessing. After a
fully successful undo, the journal is retired (renamed to
`journal.jsonl.undone`) so a repeat run is a clean no-op.

Pass `--yes` to skip the confirmation prompt on either `apply` or `undo`.

## Configuration

Copy [config.default.toml](config.default.toml) to
`<work_dir>/config.toml` to override settings per project — it's picked
up automatically if present.

```toml
[analyze]
timeout_seconds = 30   # per-file extractor timeout

[templates]
# Audio uses templates because tags are structured fields; most other
# types (documents, photos, email, video) have no template because their
# extractors already produce a complete name like "2019-03-12 Board minutes".
mp3  = "{artist} - {album} - {track:02d} - {title}"
```

If a template references a field that's missing on a given file (e.g. no
`album` tag), the proposer automatically falls back to that file's
best-scoring candidate instead.

## A typical session

```powershell
$WORK = "C:\namerescue-work"
$SRC  = "E:\restored"

& $PY -m namerescue scan     $SRC --work $WORK
& $PY -m namerescue identify --work $WORK
& $PY -m namerescue analyze  --work $WORK
& $PY -m namerescue dedupe   --work $WORK     # optional: how many duplicates?
& $PY -m namerescue propose  --work $WORK         # or: --duplicates quarantine
& $PY -m namerescue report   --work $WORK
# open C:\namerescue-work\report.html, review, edit plan.csv if needed
& $PY -m namerescue apply --plan "$WORK\plan.csv" --mode copy --dest "E:\recovered-named"
# spot-check E:\recovered-named, then when confident:
& $PY -m namerescue apply --plan "$WORK\plan.csv" --mode rename
```

If more files get restored later, just re-run `scan` (it skips files
already inventoried) and continue from `identify` — the pipeline picks up
new files without disturbing already-processed ones.

## Safety invariants

- **Read-only sources.** Source files are opened `"rb"` and never
  modified; their content and mtime are untouched. Original file hashes
  before and after a full pipeline run (including apply + undo) are
  verified identical by the test suite.
- **Dry-run by default.** `scan` through `report` never touch the
  filesystem outside the work directory. Only `apply` changes anything,
  and only after you've had a chance to review `plan.csv`/`report.html`.
- **Reversible.** Every `apply` is journaled before it acts; `undo`
  reverses it exactly.
- **No data loss.** Nothing is ever deleted. Name collisions are
  suffixed, never overwritten.
- **Corruption is expected, not exceptional.** Truncated, cross-linked,
  or garbage-prefixed files are the normal case for this tool, not an
  edge case — extractors are built to salvage what they can and never
  crash the pipeline. A file that can't be identified gets `type:
  unknown` and a generic fallback name rather than blocking the batch.

## Exit codes

`0` success · `1` fatal error · `2` completed with some per-file errors
(check `log.jsonl` and the report's error section — the run still
finished, just not every file could be processed).

## What's covered

37 file types across 9 categories: modern Office (docx/xlsx/pptx), legacy
Office and RTF (doc/xls/ppt/rtf), PDF, audio
(mp3/flac/m4a/ogg/wav/wma), images
(jpg/png/gif/tiff/heic/bmp/webp), video (mp4/mkv/avi/mov/wmv), email
(eml/msg), plain-text formats (txt/csv/html/md/json/xml), and archives
(zip/7z/rar — listed and named, never auto-extracted). See
[docs/SPEC.md §5](docs/SPEC.md#5-per-type-naming-strategies-summary) for
exactly what evidence each type's extractor looks for.

## Troubleshooting

- **A file stayed `unknown`.** Its content didn't match any known type
  signature. NameRescue never guesses a type or extension for these:
  they keep their original name **and original extension (as an
  unverified hint)** plus a `.___` marker, e.g. `IMG_0001.MOV` →
  `IMG_0001.MOV.___`, so they are easy to find and group. The `group`
  column in `plan.csv` (and the "Unknown files" section of `report.html`)
  says why: `unknown:random` (high-entropy: encrypted/scrambled/compressed
  data — nothing to recover), `unknown:zero-filled`, `unknown:empty`, or
  `unknown:unrecognized`. Change the marker with `[unknown] suffix` in
  `config.toml`.
- **A damaged `.MOV` was recovered after all.** iPhone movies keep their
  metadata (`moov`) at the end of the file; when the start of the file is
  lost but that atom survives, `identify` finds it by signature, types the
  file as `mov`/`mp4`, and the video extractor names it from the Apple
  QuickTime tags (local creation time, iPhone model, Live Photo flag), e.g.
  `2019-03-12 14.02.11 iPhone 12 Pro Live Photo.mov`. To pick this up on an
  existing work directory, re-run `identify`, `analyze`, `propose`, `report`
  (files already typed `unknown` are re-examined automatically).
- **A proposed name looks wrong.** Check `evidence` in
  `inventory.jsonl` for that record's `id` — it shows exactly what was
  extracted and why. Edit the row in `plan.csv` before applying, or edit
  `config.toml` templates and re-run `propose`.
- **I want to reprocess everything with fresh logic.** Pass `--force` to
  `identify`/`analyze`, then re-run `propose`.
