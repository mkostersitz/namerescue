# WP-06 — Extractor: video (mp4, mkv, avi, mov, wmv)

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

Module: `namerescue/extractors/video.py` ·
`types = {"mp4","mkv","avi","mov","wmv"}`

**Warning: video files are huge. Never read more than head 8 MB + tail
8 MB.** All strategies below must respect that hard cap.

### Evidence strategy

1. **Container title metadata (High when present — rare in the wild)**
   - mp4/mov: walk top-level boxes; `moov` may be at head OR tail (check
     both windows). Inside: `moov/udta/©nam` (title), `©day` (date),
     `©too`; and `mvhd` creation_time (seconds since 1904 — convert;
     ignore the zero epoch). Camera clips: creation_time is reliable →
     High .87 `"{dt:%Y-%m-%d %H.%M.%S} video"`; authored title → High .9.
   - mkv: EBML walk to `Segment/Info`: `Title`, `DateUTC`, `MuxingApp`.
   - avi: RIFF `LIST INFO` chunk: `INAM` (title), `ICRD` (date), `ISFT`.
   - wmv: ASF Content Description Object (GUID
     `75B22633-668E-11CF-A6D9-00AA0062CE6C`) → title/author.
2. **Technical descriptor (Low, always achievable)** — duration,
   resolution, codec fourcc from the same header walk → e.g.
   `"video 2019-06-02 12m34s 1920x1080"` (.25; include date only if a
   container creation time exists).
3. Populate fields: `title date duration_s width height codec muxer`.

### Implementation notes

- **No heavy deps.** Prefer hand-rolled box/chunk walkers (each is
  ~40–80 lines) over `pymediainfo` (needs a native DLL) or hachoir
  (unmaintained). All four container walks are well-documented binary
  structures; parse defensively — every length field may be garbage, so
  bounds-check against the read window and stop on nonsense.
- Truncated tail is the common damage: mp4 with `moov` at the end loses
  ALL metadata — detect `mdat`-but-no-`moov` and emit only the Low
  descriptor with whatever `ftyp`/`mdat` tells you, `damaged=True`.
- mkv EBML: only descend into `Segment>Info`; skip Clusters (that's the
  bulk data).

### Package-specific acceptance criteria

- Fixture mp4 (hand-built boxes in the fixture generator: ftyp+moov with
  mvhd creation_time + udta ©nam) → High title candidate.
- Same mp4 with moov moved after a large fake mdat, file truncated before
  moov → Low descriptor, `damaged=True`, no crash.
- Fixture avi with `LIST INFO INAM` → High.
- Fixture mkv with Segment Title → High.
- 100 MB sparse fixture (created with seek-write, not stored in repo) →
  extract() completes reading ≤ 16 MB (assert via a counting file-open
  monkeypatch or wrapper).
