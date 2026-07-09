# PDF extractor (WP-03)

Module: `namerescue/extractors/pdf.py` · `types = {"pdf"}` · dependency:
`pypdf` (pure Python, already pinned/installed).

## Evidence strategy

1. **DocInfo / XMP title (+ creation date) — High.** Reads `/Title` and
   `/CreationDate` via `pypdf`'s `reader.metadata` (DocInfo), falling back
   to XMP `dc:title` / `dc:date` when DocInfo is absent. Junk titles
   (empty, `"Untitled"`, `"Document1"`, …) are discarded. Printer-driver
   title wrappers that stash the *original* source filename as the whole
   title — `"Microsoft Word - Budget_2020.doc"`, `"Newsletter.pub"` — are
   unwrapped to the inner stem (`Budget_2020`, `Newsletter`); this is still
   authored metadata, so it stays High.
   - Title + date → `"{created:%Y-%m-%d} {title}"`, source
     `docinfo-title-date` (or `xmp-title-date` if sourced from XMP).
   - Title alone → the title, source `docinfo-title` / `xmp-title`.
   - Wrapped title → the inner stem, source `docinfo-title-msword-inner`,
     `docinfo-title-wrapper-inner`, or the `xmp-` equivalents.
2. **First-page headline text — Medium.** Only tried when DocInfo/XMP gave
   nothing. Extracts text from up to the first 10 pages (`page.extract_text()`),
   stopping at the first page that yields a usable line; skipped entirely
   for encrypted PDFs. A line qualifies if it has ≥ 3 words and ≥ 60 %
   alphabetic characters; a line that is also short (< 90 chars) and
   followed by a similarly short/blank line is preferred (headline shape).
   Scanned PDFs (no text layer) naturally yield nothing here — OCR is out
   of scope. Source: `pdf-first-page-headline`.
3. **Raw byte-scan salvage — Low, `damaged=True`.** Used only when `pypdf`
   cannot open the file at all — the classic recovered-PDF failure, since
   the xref table and trailer live at the *end* of the file and are the
   first thing truncation destroys. Scans the first 2 MB for a `/Title
   (…)` or `/Title <hex>` object (decoding PDF literal escapes / hex /
   UTF-16BE) and a `/CreationDate` object nearby. Source:
   `salvage-title[-date|-msword-inner|-wrapper-inner]`.

## Implementation notes

- Every `pypdf` call is wrapped individually (`_safe()`); malformed input
  raises a wide variety of exception types, and a reader that constructs
  successfully can still fail on specific accessors (a given page, XMP,
  metadata).
- `%PDF-` may sit up to ~1 KB into a recovered file (matches `identify`'s
  own tolerance) — the extractor seeks to it before handing bytes to
  `pypdf`.
- Caps: 20 MB read cap; text extraction bounded to the first 10 pages; raw
  salvage scans the first 2 MB only.
- Encrypted PDFs: `reader.decrypt("")` is attempted (best-effort, ignored
  on failure); DocInfo/XMP are still tried since PDF encryption often
  leaves the empty-user-password case readable; page-text extraction is
  skipped entirely for encrypted files.
- Opening is confirmed by forcing page-tree resolution (`len(reader.pages)`)
  right after construction — some malformed PDFs only raise once the page
  tree is actually walked, not at `PdfReader()` construction time.

## Tests

`tests/extractors/test_pdf.py`, fixtures in the local, non-shared
`tests/extractors/_pdf_fixtures.py` (built at runtime with `pypdf`'s
writer; nothing committed as a binary blob). Covers: title+date → High
with formatted date; MS-Word and generic printer-driver title unwrapping;
junk-title discard; headline-shaped first-page text → Medium; last-40 %
truncation (xref/trailer gone, DocInfo intact) → salvage candidate with
`damaged=True`; encrypted PDF → no crash, DocInfo used when readable;
`%PDF-` header + random bytes → no crash; empty file → no crash; missing
file → no crash.
