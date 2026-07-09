# WP-04 — Extractor: audio (mp3, flac, m4a, ogg, wav, wma)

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

Module: `namerescue/extractors/audio.py` ·
`types = {"mp3","flac","m4a","ogg","wav","wma"}`

### Evidence strategy

1. **Tags (High)** — use `mutagen` (pure Python, pin it): ID3v2 (mp3),
   Vorbis comments (flac/ogg), MP4 atoms (m4a), ASF (wma), RIFF INFO (wav).
   Extract artist, albumartist, album, title, tracknumber, discnumber,
   date/year. Candidate shapes (emit all that have the fields, best first):
   - artist+album+track+title → `"{artist} - {album} - {track:02d} - {title}"` (High .95)
   - artist+title → `"{artist} - {title}"` (High .88)
   - title only → `"{title}"` (Medium .6 — bare titles are often junk like "Track 1")
   Junk filters: skip `Track N`, `AudioTrack NN`, `Unknown Artist/Album`,
   empty, all-digits titles.
2. **ID3v1 tail (High .85, damaged-tolerant)** — mp3 only: last 128 bytes
   starting `TAG`. Works even when ID3v2 head is destroyed; if ID3v2 was
   unreadable but v1 present, set `damaged=True`.
3. **Descriptor fallback (Low)** — from mutagen `info` (or manual frame
   probe if mutagen fails): duration, bitrate, channels → e.g.
   `"audio 03m41s 320kbps"` (.2). Evidence fields even without candidates.

### Implementation notes

- Deps: `mutagen` only. Wrap every mutagen call; it raises on corrupt
  headers. If full-file open fails, retry mp3 path with a head-only ID3v2
  parse (mutagen `ID3(fileobj)` on first 1 MB) and the v1 tail read.
- Caps: read head 1 MB + tail 128 KB when in salvage mode; mutagen's own
  full-file open is acceptable for well-formed files (it seeks, doesn't
  slurp).
- Normalize track number `"3/12"` → 3. Keep unicode as-is (sanitizer is
  core's job).
- Populate fields: `artist album title track disc year duration_s bitrate`.

### Package-specific acceptance criteria

- Fixture mp3 (smallest valid MPEG frame + ID3v2 tags via mutagen) with
  artist/album/track/title → `.95` candidate in the exact 4-part shape.
- Fixture flac (mutagen-written Vorbis comments) → High.
- mp3 with ID3v2 region overwritten by zeros but valid ID3v1 tail →
  High from v1, `damaged=True`.
- Title "Track 1" alone → no High/Medium candidate (junk filter).
- wav with no INFO chunk → Low descriptor with duration.
