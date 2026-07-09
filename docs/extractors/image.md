# Image extractor (WP-05)

Module: `namerescue/extractors/image.py` ·
`types = {"jpg", "png", "gif", "tiff", "heic", "bmp", "webp"}` ·
dependencies: `Pillow` (required), `pillow-heif` (optional, guarded import).

## Evidence strategy

1. **EXIF / XMP — High.** An XMP preserved-original-filename tag
   (`photoshop:PreservedFileName` / `…:RawFileName`, element or attribute
   form) is a direct hit → `.97`, candidate = that stem (extension
   stripped). Otherwise EXIF `DateTimeOriginal` (Exif sub-IFD), falling
   back to `DateTimeDigitized` ("CreateDate") and then base-IFD `DateTime`,
   combined with camera `Model` → `.9`
   (`"{dt:%Y-%m-%d %H.%M.%S} {model}"`), or the datetime alone → `.87`.
   EXIF datetimes are parsed strictly against `"YYYY:MM:DD HH:MM:SS"`;
   all-zero values (`"0000:00:00 00:00:00"`) are rejected. GPS
   lat/lon (if present) is decoded from the GPS sub-IFD and stored in
   `fields["gps"]` as `"lat,lon"` (no candidate, no network — left for a
   later reverse-geocoding pass).
2. **Embedded text — Medium.** PNG `tEXt`/`iTXt` `Title` (preferred) or
   `Description`, JPEG COM comment, XMP `dc:title`, and EXIF
   `ImageDescription` — each only when it looks like clean prose (≥ 3
   words, ≥ 60% alnum/space/punct characters), matching the heuristic used
   by the text extractor.
3. **Descriptor — Low.** `"photo {width}x{height}"` (`.2`), added only when
   nothing better was found.

## Implementation notes

- `Image.open(path)` is used lazily (header-only); **`.load()` is never
  called**, so truncated/garbage pixel data can't force a full decode or a
  crash. `img.getexif()` + `.get_ifd(0x8769)` (Exif sub-IFD) / `.get_ifd(0x8825)`
  (GPS sub-IFD) supply the tags.
- XMP is read with a small set of bounded regexes directly against the raw
  file head, not a real XML parser — Pillow's own `getxmp()` needs the
  optional `defusedxml` dependency (not installed here) and a hand-rolled
  parser avoids any XXE surface entirely.
- **HEIC**: `import pillow_heif` is guarded in a `try/except`; on success it
  registers a normal Pillow opener and HEIC flows through the exact same
  EXIF/XMP code path as every other format — no format-specific branching
  needed. If the import fails, or Pillow still can't open the file, a
  best-effort fallback scans the first 4 MB for a `ftyp` box followed by an
  embedded classic-TIFF signature (`II*\0`/`MM\0*`) and runs it through the
  same hand-rolled TIFF-IFD reader described below (`damaged=True`). This
  fallback does not attempt a full ISO-BMFF `meta`/`iinf`/`iloc` box walk —
  it is intentionally best-effort, matching the brief.
- **Manual JPEG salvage** (used only when Pillow can't open the file at
  all): walks marker segments in the first 1 MB looking for `APP1`
  `Exif\0\0`, then hands the TIFF blob to a ~90-line hand-rolled TIFF-IFD
  reader (`_parse_tiff_exif` / `_read_ifd` / `_decode_tiff_value`, both
  little- and big-endian) that extracts `DateTimeOriginal`,
  `DateTimeDigitized`, `DateTime`, `Make`, `Model`, `ImageDescription`.
  Bounded against hostile input: IFD entry count capped at 200, every
  offset bounds-checked against the buffer before it's dereferenced.
  `damaged=True` whenever this path produces a candidate.
- Caps: our own head read is 4 MB (`_READ_CAP`); the JPEG manual marker
  walk is further bounded to the first 1 MB of that head.
- Read-only (`"rb"`), no network, never raises — every stage (Pillow open,
  EXIF/XMP extraction, manual salvage) is individually wrapped so a failure
  at one stage just leaves `Evidence` as far as it got rather than
  aborting the whole call.

## Tests

`tests/extractors/test_image.py`, fixtures in the local, non-shared
`tests/extractors/_image_fixtures.py` (built at runtime with Pillow;
nothing committed as a binary blob, everything under 50 KB). Covers:
well-formed JPEG with `DateTimeOriginal` + `Model` → High, name matches
`"{date} {time} {model}"`; PNG `tEXt` `Title` → Medium; JPEG truncated to
30% (and separately 60%) → EXIF survives in the head, High candidate, no
crash; XMP `PreservedFileName` → `.97` candidate equal to the preserved
stem; BMP/GIF with no metadata → Low dimensions-only descriptor; zeroed
EXIF datetime rejected; correct magic header (jpg/png/gif/bmp/webp/heic)
followed by random bytes → no crash; empty file → no crash; missing file →
no crash; a real HEIC round-trip through `pillow_heif` when it's
importable; the manual HEIC-fallback TIFF reader exercised directly against
a hand-built `ftyp` + embedded-TIFF buffer.
