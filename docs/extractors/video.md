# Video extractor (WP-06)

`namerescue/extractors/video.py` handles `mp4`, `mkv`, `avi`, `mov`, `wmv`.
One `VideoExtractor` instance covers all five types; the concrete container
is sniffed from content (magic bytes / box structure) rather than trusted
from the filename, since a recovered file's extension may be wrong or
missing.

## Read cap

**Never more than head 8 MiB + tail 8 MiB (16 MiB total).** The file is
opened once, read-only; `_read_windows()` reads the first `min(size, 8
MiB)` bytes, and only if the file is bigger than 8 MiB seeks near the end
for up to another 8 MiB. All parsing works purely off those two in-memory
byte slices -- no further seeks or reads happen once they're captured, so
this bound holds even on a pathologically large or sparse file (verified by
`test_read_cap_on_huge_sparse_file`, a 100 MiB fixture built with sparse
seek-writes).

## Evidence strategy

| Container | High (authored) | Low (always attempted) |
|---|---|---|
| mp4/mov | `moov/udta/©nam` title (.90); else `mvhd` creation_time as a camera-clip name, `"{date} {time} video"` (.87) | duration/width×height/codec fourcc from `mvhd`/`tkhd`/`stsd` |
| mkv | `Segment/Info/Title` (.90) | `Segment/Info/Duration` (+ `TimecodeScale`), `MuxingApp` |
| avi | `RIFF/LIST INFO/INAM` (.90) | `LIST hdrl/avih` (width/height/duration), `LIST hdrl/LIST strl/strh` codec fourcc |
| wmv | ASF Content Description Object title (.90) | ASF File Properties Object creation date + duration |

Every container also always emits a Low (`BAND_LOW + 0.10` = .25)
technical descriptor candidate of the shape `"video [date] [MmSSs]
[WxH] [codec]"`, built from whatever subset of fields was recoverable
(the brief's "always achievable" descriptor).

`fields` populated when available: `title date duration_s width height
codec muxer`.

### mp4/mov specifics

* `moov` commonly sits at the very end of the file (written last, after
  the media data). Both the head and tail windows are box-walked and the
  first complete `moov` found in either wins (head preferred if both
  windows happen to contain one).
* `mdat` present with no `moov` reachable in either window is treated as
  the common truncation case (metadata cut off by recovery, or metadata
  simply outside both windows on a huge file): only the Low descriptor is
  emitted and `Evidence.damaged = True`.
* Box walking bounds-checks every declared size against the window and
  stops instead of trusting a garbage length field; a box whose declared
  size overruns the window is yielded once (whatever's available) then
  iteration stops, since the next sibling's offset can no longer be
  trusted.

### Apple / QuickTime metadata (iPhone MOV, Live Photos)

* `moov/meta` is parsed as a QuickTime metadata atom: `hdlr` (`mdta`),
  `keys` (reverse-DNS names) and `ilst` (items whose type is the 1-based
  index into `keys`, each holding a `data` atom: type indicator, locale,
  value). Both the QuickTime layout and the ISO layout (leading
  version/flags) are accepted; truncated tables yield what was readable.
* Keys used: `com.apple.quicktime.creationdate` (**local** wall-clock time
  plus UTC offset — the time shown on the phone, preferred over the
  UTC-ish `mvhd` time), `make`, `model`, `software`, `location.ISO6709`
  (fields only, never in the name), `content.identifier` (the UUID that
  pairs a Live Photo video with its still; kept as field
  `content_identifier` for future pairing), `still-image-time` /
  `live-photo-info` (Live Photo marker).
* Name: `YYYY-MM-DD HH.MM.SS {model}[ Live Photo]` (High, 0.88, source
  `mov-apple-creationdate`); an authored `udta` title still outranks it.
  Dates outside 1995–2100 are ignored.
* **Recovered files without a head:** when no `ftyp` is found and no
  `moov` is reachable by walking, `moov` is located by its strict
  signature (`moov` followed by an `mvhd` child of exactly 108/120 bytes,
  see `namerescue/core/isobmff.py`) in the head/tail windows. Such files
  are flagged `damaged`.

### mkv specifics

EBML walking only ever descends `Segment -> Info`; if something before
`Info` (e.g. a giant `Cluster`, out of spec order but possible in damaged
files) doesn't fully fit the window, the walk stops rather than guessing
where the next sibling starts. `Cluster` (the bulk media data) is never
descended into.

### avi specifics

Chunks are walked at the top RIFF level and one level into `LIST hdrl`
(for `avih`) and `LIST strl` (for `strh`'s codec fourcc, video streams
only, first match). `LIST INFO` is expected before `LIST movi` in file
order (the common convention, and one that lets `INFO` be read without
scanning past the huge `movi` payload) -- if a file instead puts `INFO`
after a `movi` whose declared size overruns the head window, `INFO` will
not be found; only the Low descriptor is produced in that case, no crash.

### wmv specifics

Only the ASF Header Object's top-level sub-objects (0..N, right after the
30-byte header preamble) are scanned: Content Description Object
(`{75B22633-668E-11CF-A6D9-00AA0062CE6C}`) for title/author, File
Properties Object (`{8CABDCA1-A947-11CF-8EE4-00C00C205365}`) for creation
date and play duration. Both are always near the start of a well-formed
ASF file, well inside the head window.

## Known limitations (documented, not bugs)

* Resolution/codec extraction only looks at the **first** `trak`/`strl`
  found; a file whose first track is audio (not video) will not surface
  width/height/codec even though a later video track has them. This only
  affects the Low descriptor's enrichment, not title detection.
* AVI's `LIST INFO` is only searched at the top RIFF level and as a
  sibling before `movi`; some encoders instead append it after `movi` /
  `idx1` near the end of the file. Because AVI (unlike mp4) has no
  documented "check the tail too" requirement in the frozen contract, this
  extractor does not tail-scan AVI/MKV/WMV -- only mp4/mov's `moov` is
  checked at both ends, per the work package.
* wmv title/author strings are decoded as UTF-16LE per the ASF spec; a
  garbled length field simply yields no title rather than a crash (bounds
  checked against the object payload).

## Testing

`tests/extractors/test_video.py` (fixtures in the private
`tests/extractors/_video_fixtures.py`, generated at runtime, nothing
committed as a blob, nothing over 50 KB except two seek-written sparse
files that stay tiny on disk):

* well-formed mp4 (title + creation time), avi (`INAM`), mkv (`Title`),
  wmv (Content Description) -> High-band candidate matching the source.
* mp4 with creation_time only (no title) -> High `.87` camera-clip name.
* mp4 with `mdat` and no reachable `moov` -> Low descriptor only,
  `damaged=True`, no crash.
* every container truncated at 60% -> no crash.
* every container's correct magic header followed by random bytes -> no
  crash.
* empty file / missing file -> no crash, empty `Evidence`.
* a 100 MiB sparse mp4 -> extractor reads at most 16 MiB total (asserted
  via a counting `open()` wrapper monkeypatched onto the module).
* a 20 MiB mp4 with `moov` placed only in the last 8 MiB -> still found
  (head-or-tail window scan).

Run: `python -m pytest tests/extractors/test_video.py
tests/core/test_contract_all_extractors.py -q`
