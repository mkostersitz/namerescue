# WP-05 — Extractor: images (jpg, png, gif, tiff, heic, bmp, webp)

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

Module: `namerescue/extractors/image.py` ·
`types = {"jpg","png","gif","tiff","heic","bmp","webp"}`

### Evidence strategy

For photos the goal is a sortable, album-friendly name; camera metadata is
king. EXIF lives in the file HEAD, so even truncated photos usually yield it.

1. **EXIF (High)** — `DateTimeOriginal` (fall back `CreateDate`,
   `DateTime`), camera `Make`/`Model`, and if present GPS lat/lon and
   original filename tags (`ImageDescription`, XMP `RawFileName` /
   `PreservedFileName` — a direct hit when present!).
   - preserved original filename → High .97, candidate = that stem.
   - datetime + model → High .9: `"{dt:%Y-%m-%d %H.%M.%S} {model}"`
   - datetime only → High .87: `"{dt:%Y-%m-%d %H.%M.%S}"`
   Timestamps double as dedup-friendly sort keys; keep seconds.
2. **Embedded text (Medium)** — PNG `tEXt/iTXt` `Title`/`Description`
   keys; JPEG COM segment if ≥ 3 words of clean text; XMP `dc:title`.
3. **Descriptor (Low)** — dimensions + format, e.g. `"photo 4032x3024"`
   (.2). GPS coordinates, if present, go into `fields` (`gps=lat,lon`) for
   a possible later reverse-geocoding pass (out of scope now — no network).

### Implementation notes

- Deps: `Pillow` (pin). Use `Image.open` lazily — it reads headers only
  until forced; **never call `.load()`** (avoids decoding megapixels and
  tolerates truncated image data). `img.getexif()` + `.get_ifd()` for GPS
  and Exif sub-IFD. For HEIC, Pillow needs `pillow-heif` — pin it; if it
  fails to import at runtime, fall back to a manual `ftyp`-box walk
  reading the `meta`/`Exif` item (best-effort) rather than crashing.
- If Pillow refuses the file entirely, manual salvage: JPEG — walk marker
  segments in the first 1 MB, find `APP1` `Exif\0\0`, parse the TIFF IFD
  for the three datetime tags + Model (a small hand-rolled TIFF-IFD reader,
  ~80 lines, big+little endian); set `damaged=True`.
- Caps: read at most first 4 MB (EXIF/XMP live there) + Pillow header open.
- EXIF datetimes are `"YYYY:MM:DD HH:MM:SS"` — parse strictly, reject
  `0000:…` zeros.

### Package-specific acceptance criteria

- Pillow-generated JPEG fixture with EXIF DateTimeOriginal+Model →
  High .9 `"2021-07-14 18.03.22 Canon EOS 80D"`-shaped candidate.
- PNG with tEXt Title → Medium.
- JPEG truncated to first 30 % (EXIF intact, image data gone) → still High
  datetime candidate, `damaged=True` or clean (either acceptable, no crash).
- XMP `PreservedFileName` present → .97 candidate equal to preserved stem.
- BMP (no metadata) → Low dimensions descriptor only.
