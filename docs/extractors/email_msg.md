# email extractor (WP-07)

Module: `namerescue/extractors/email_msg.py` · `types = {"eml", "msg"}`

One module, two unrelated container formats — the frozen contract passes
only `(path, size)`, no type hint, so `extract()` self-sniffs: OLE
compound-file magic (`D0 CF 11 E0 A1 B1 1A E1`) → `.msg` path, everything
else → `.eml` path. PST/OST mailbox stores are out of scope (containers
needing their own export pipeline, not a rename target).

Target shape: `"{date:%Y-%m-%d} {from} - {subject}"`, degrading gracefully
when a component is missing (subject-only, header-only, etc.).

## eml (RFC 5322)

1. **Strict parse — High.** stdlib `email.message_from_bytes` with
   `policy=default` on the first 512 KB. This policy automatically decodes
   RFC 2047 encoded-words and folds addresses, so `Subject`/`From`/`Date`
   come back already normalized — no manual `decode_header` needed on this
   path. Bands: all three present → **.92**; subject + (date or from) →
   **.87**; subject only → **.60**; no subject but date/from survived →
   **.25** (Low, header-only naming).
2. **Tolerant header scrape — Medium, `damaged=True`.** Triggered only when
   the strict parse finds *none* of Subject/From/Date — the case where
   recovery tools glue binary garbage in front of the real headers, so the
   RFC 5322 line-oriented parser never finds a valid header block at
   offset 0. A multiline regex (`^(Subject|Date|From):\s*(.+)$`, tolerant
   of `\r\n`/`\n`) scans the same 512 KB window for the first occurrence of
   each field, independent of what precedes them. Fixed at **.55**
   regardless of how many of the three fields were recovered, per the
   acceptance criterion ("10 KB garbage + real headers → Medium, damaged").

Subject cleanup (both paths): `Re:`/`Fw:`/`Fwd:`/`AW:`/`SV:` chains collapse
to a single **`Re `** prefix with no colon (`"Re: Re: RE: Budget"` →
`"Re Budget"` — this is the literal acceptance-criteria shape, not a
sanitization artifact; the core's `sanitize_stem` still runs downstream).
Leading mailing-list `[tag]` segments are stripped only while text remains
after removal, interleaved with the reply-chain stripping so either order
(`"[ANNOUNCE] Fwd: ..."` or `"Fwd: [ANNOUNCE] ..."`) collapses the same way.

`From`/`To` reduce to the display name, or the address local-part when no
display name is present (`email.utils.parseaddr`).

## msg (OLE / Outlook)

Direct **`olefile`** property-stream reads — no `extract-msg` dependency.
See "Why olefile-direct" below.

1. **Property streams — High.** Reads three fixed-tag streams via
   `ole.openstream("__substg1.0_<tag><type>")`:
   - Subject: tag `0037`, type `001F` (UTF-16LE) or `001E` (ANSI) fallback.
   - Sender name: tag `0C1A`, same type fallback.
   - Display-To: tag `0E04` (fields only, not part of the candidate name).
   - Client submit time: tag `0039`, type `0040` (`PT_SYSTIME`/FILETIME —
     8-byte little-endian 100 ns ticks since 1601-01-01, converted via a
     fixed epoch-delta constant to a UTC `datetime`).
   Same band function as eml (`_band_for`): subject+date+sender → **.92**,
   subject + one of them → **.87**, subject only → **.60**.
2. **Raw UTF-16LE scan — Medium, `damaged=True`.** Used when `olefile`
   can't open the file at all, or opens it but none of the three properties
   were found (FAT/directory corruption is common in recovered `.msg`
   files). Scans up to 4 MB for `(printable-byte, 0x00)` runs of 6+
   characters, discards obvious structural noise (`__substg1.0_...`,
   `__properties_version1.0`, `__nameid_version1.0`, the literal
   `"Root Entry"` directory-entry name that's present in *every* compound
   file), and takes the longest surviving run as a subject-shaped
   candidate at a fixed **.55**.

### Why olefile-direct (not `extract-msg`)

Both `extract-msg` and `olefile` are installed. The brief calls
olefile-direct "preferred if subject/sender/date extraction proves
reliable" — it did, and it's the better fit here for three reasons:

- **Contract rule 3 (never raise, corrupt input is normal).** `extract-msg`
  is built to open a *complete, working* `.msg` and raises a fairly wide
  exception surface (and sometimes just hangs or partially initializes) on
  truncated/corrupted input, since its own scope is "read a real mailbox
  item," not "salvage fragments." Reading three named property streams
  directly with `olefile` — itself tolerant by default (`raise_defects`
  only escalates to an exception at `DEFECT_FATAL`, i.e. bad magic bytes;
  everything else is a logged warning) — keeps the failure surface small
  and fully under this module's own `try/except`.
- **No large intermediate object graph.** `extract-msg` builds a full
  `Message` object (attachments, recipients, RTF/HTML body conversion) to
  answer a question this extractor only needs three tiny answers to.
  `olefile` streams exactly the bytes requested.
- **Smaller dependency surface**, per the brief's own tie-breaker.

The trade-off: property-tag knowledge (subject `0037`, sender `0C1A`, etc.)
lives in this module instead of being abstracted by a library. That's a
small, well-documented, stable set (MS-OXPROPS), so the trade is worth it.

## Caps and dependencies

- eml: 512 KB head read (`_EML_READ_CAP`).
- msg: 4 MB cap on the raw-scan fallback (`_MSG_READ_CAP`); property-stream
  reads themselves are unbounded by cap but are tiny by construction
  (single named streams, never the whole file).
- Stem clipped to 140 chars (`_STEM_MAX`).
- Dependencies: stdlib `email`; `olefile` (already installed/pinned).
  `extract-msg` is available in the environment but intentionally unused —
  see above.
- Read-only (`open(path, "rb")`); `extract()` never raises (top-level
  catch-all in `EmailExtractor.extract` in addition to the per-branch
  guards).

## Fields

`subject`, `from`, `from_addr` (eml only — msg's sender stream has no
reliable separate address property at the tags read here), `to`, `date`
(`%Y-%m-%d`, template-friendly string, not a `datetime`).

## Tests

`tests/extractors/test_email_msg.py`, fixtures in the local, non-shared
`tests/extractors/_email_fixtures.py` (per WP-07 orchestration: the shared
`tests/fixtures/make_fixtures.py` is off-limits for this package).
Deterministic, well under 50 KB per fixture. Covers: full-header eml → High
.92 with RFC 2047 decoding verified; `Re:`/`Fwd:`/`[tag]` chain collapsing
(both orderings); missing-Date still emits a candidate; subject-only →
Medium; 10 KB leading garbage → Medium scrape + `damaged=True`; eml
60 %-truncation and "header-ish line + random bytes" → no crash; empty/
missing file → no crash for both types.

The `.msg` fixture builder (`build_msg_bytes` in `_email_fixtures.py`) is
not a magic-byte stub — it hand-assembles a genuinely `olefile`-navigable
minimal OLE2 compound file (one FAT sector, one directory sector, up to
three property streams padded to 4096 bytes so they land in regular FAT
sectors and the fixture doesn't also need to hand-build a MiniFAT chain).
This lets the "well-formed msg → High" acceptance criterion actually
exercise the property-stream read path, not just the raw-scan fallback.
Also covers: 60 %-truncation and OLE-magic-plus-random → no crash; no
properties present → no candidates but no crash; empty/missing file → no
crash.

## Acceptance criteria status

All package-specific acceptance criteria from the WP-07 brief are met:
full-header eml → High .92 with encoded-words decoded; `Re: Re: RE:
Budget` → `Re Budget`; 10 KB binary garbage + real headers → Medium
scrape with `damaged=True`; generated msg fixture with subject+sender+
submit time → High; eml missing Date → subject-based candidate still
emitted.

## Suspected core bug (reported, not fixed — out of scope for this WP)

`namerescue/core/registry.py::load_extractors` builds `type -> extractor`
by iterating `extractor.types` and doing `mapping[type_id] = extractor`
per type, with a warning on collision ("last module wins", and which
module wins depends on `pkgutil.iter_modules` filesystem enumeration
order, which is not alphabetically guaranteed on every platform). Not
triggered by this WP (email_msg.py is the sole owner of both `eml` and
`msg`), but worth flagging: if two extractor modules ever legitimately
need to share ownership of a type (e.g. a future dedicated `.msg`-only
module coexisting with this one), the winner is nondeterministic rather
than an explicit priority/merge rule.
