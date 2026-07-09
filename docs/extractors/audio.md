# Audio extractor (WP-04)

Module: `namerescue/extractors/audio.py` ·
`types = {"mp3", "flac", "m4a", "ogg", "wav", "wma"}` · dependency:
`mutagen` (pure Python, already pinned/installed).

## Evidence strategy

1. **Authored tags — High.** `mutagen.File(path, easy=True)` auto-detects
   the container from content (not the filename extension, which cannot be
   trusted for recovered files) and reads whichever tag format applies:
   ID3v2 (mp3, via `EasyID3`), Vorbis comments (flac/ogg), MP4 atoms (m4a,
   via `EasyMP4`), ASF attributes (wma — `Title`/`Author`/`WM/AlbumArtist`/
   `WM/AlbumTitle`/`WM/TrackNumber`/`WM/PartOfSet`/`WM/Year`), or an
   embedded `id3 ` RIFF chunk (wav). Candidate shapes, best first (all that
   have the required fields are emitted):
   - artist+album+track+title → `"{artist} - {album} - {track:02d} - {title}"` (`.95`)
   - artist+title → `"{artist} - {title}"` (`.88`)
   - title only → `"{title}"` (`.6` — Medium; a bare title is often junk)
   Junk filters drop `Track N`, `AudioTrack NN`, `Unknown Artist`/`Unknown
   Album`, empty strings, and all-digit titles before they can produce a
   candidate (they can still appear verbatim in `Evidence.fields`).
2. **ID3v1 tail salvage — High, `damaged=True`.** mp3 only. mutagen itself
   silently falls back to the ID3v1 trailer when the ID3v2 head is missing
   or unparseable; the extractor detects that case (no literal `ID3`
   signature at offset 0 despite tags being present) and flags `damaged`.
   When the whole-file open raises outright, an explicit bounded fallback
   re-parses a head-capped ID3v2 region and independently reads the last
   128 bytes for a `TAG` trailer (ID3v1 / v1.1, including the track byte).
3. **RIFF `LIST/INFO` chunk — High** (wav only, manual parse). mutagen's
   `WAVE` class reads an embedded `id3 ` chunk but not the classic
   `INFO`/`INAM`/`IART`/`IPRD`/`ICRD` convention, so this extractor scans
   for it directly (bounded, iteration-capped) as a fallback when no other
   tags were found.
4. **Descriptor fallback — Low (`.2`).** Duration + bitrate from stream
   info, e.g. `"audio 03m41s 320kbps"`. Populated in `Evidence.fields`
   (`duration_s`, `bitrate` in kbps) even when no candidate fires.

`Evidence.fields` keys: `artist album title track disc year duration_s
bitrate`. Track/disc numbers are normalized (`"3/12"` → `"3"`); unicode is
kept as-is (sanitization is the core's job).

## Implementation notes

- Every mutagen call is wrapped; corrupt headers raise a variety of
  exception types depending on the container.
- Read caps: mutagen's own whole-file open seeks rather than slurping for
  well-formed input. Salvage mode (used when that open raises) caps reads
  to a 1 MB head (ID3v2 re-parse / RIFF INFO scan) and a 128 KB tail
  (ID3v1). The RIFF INFO chunk walk has both a byte-range bound (must fit
  inside the 1 MB head buffer) and a fixed iteration budget, so a hostile
  chunk-size field cannot spin the parser.
- `isinstance(mf, ASF)` is checked explicitly before falling back to the
  generic "easy dict" tag reader — `ASFTags` looks dict-like (has `.get`)
  but uses capitalized Windows Media key names, not the lowercase
  `title`/`artist`/… keys that `EasyID3`/`EasyMP4`/native Vorbis comments
  share.

## Tests

`tests/extractors/test_audio.py`, fixtures in the local, non-shared
`tests/extractors/_audio_fixtures.py` (hand-assembled minimal MPEG frame
train / `fLaC` STREAMINFO block / RIFF-WAVE, tagged in place with
`mutagen`; nothing committed as a binary blob). Covers: full mp3 tags →
`.95` four-part High candidate; track-with-total (`"3/12"`) normalization;
flac tags → High; ID3v2 destroyed but ID3v1 tail intact → High candidate
with `damaged=True`; `"Track 1"` / `"Unknown Artist"`/`"Unknown Album"`
junk filtering; untagged wav → Low descriptor with duration; mp3/flac
truncated at 60 % → no crash; mp3/wav magic header + random bytes → no
crash; empty file → no crash; missing file → no crash; bare untagged
mp3/flac → no crash, no spurious candidate.
