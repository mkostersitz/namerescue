"""PDF extractor (WP-03).

Evidence strategy, in priority order:

1. DocInfo / XMP title (+ creation date) — High. Junk titles ("Untitled",
   empty) are discarded. Printer-driver title wrappers ("Microsoft Word -
   Budget_2020.doc", "Newsletter.pub") are unwrapped to the original
   filename stem — still authored metadata, still High.
2. First-page headline-shaped text line — Medium. Skipped for encrypted
   PDFs and scanned pages (no text layer): OCR is out of scope.
3. Raw byte-scan salvage for a ``/Title`` (and ``/CreationDate``) object in
   an intact head, used only when ``pypdf`` cannot open the file at all
   (the classic recovered-PDF failure: xref/trailer live at the end and are
   the first thing truncation destroys) — Low, ``damaged=True``.

Deps: ``pypdf`` (pure Python), pinned in ``requirements.txt``. Every
``pypdf`` call is wrapped individually — it raises a wide variety of
exceptions on malformed input, and a partially-open reader can still fail
on specific accessors (metadata, a given page, xmp) even after
construction succeeds.

Caps: 20 MB read cap; text extraction bounded to the first 10 pages (in
practice usually stops after page 1, the moment a Medium candidate is
found); raw salvage scans the first 2 MB only. The ``%PDF-`` header may sit
up to ~1 KB into a recovered file (matches ``identify``'s tolerance) — seek
to it before handing bytes to ``pypdf``.
"""

from __future__ import annotations

import re
from datetime import datetime
from io import BytesIO
from typing import TYPE_CHECKING

from ..core.plugin import BAND_HIGH, BAND_LOW, BAND_MEDIUM, Evidence, Extractor, NameCandidate

if TYPE_CHECKING:
    from pypdf import PdfReader as _PdfReaderType

try:
    from pypdf import PdfReader
except Exception:  # pragma: no cover - pypdf is a pinned, required dependency
    PdfReader = None  # type: ignore[assignment]

_READ_CAP = 20 * 1024 * 1024  # 20 MB
_HEADER_SCAN = 1024  # "%PDF-" may sit up to ~1 KB into a recovered file
_MAX_PAGES = 10
_SALVAGE_SCAN = 2 * 1024 * 1024  # raw byte-scan window for damaged files
_STEM_MAX = 96
_HEADLINE_MAX_LEN = 90
_HEADLINE_MIN_WORDS = 3
_HEADLINE_MIN_ALPHA_RATIO = 0.6

_JUNK_TITLES = {
    "untitled",
    "untitled1",
    "untitled document",
    "document1",
    "new document",
}

# "Microsoft Word - Budget_2020.doc" -> "Budget_2020": the print-to-PDF
# driver stashed the original filename (with its source extension) as the
# whole title. Still authored metadata, so this stays High.
_MSWORD_WRAP_RE = re.compile(r"^Microsoft\s+Word\s*-\s*(?P<stem>.+?)\.docx?$", re.IGNORECASE)

# Other common printer-driver wrappers (PDFCreator and friends) that leave
# the source filename, extension included, as the title.
_GENERIC_WRAP_RE = re.compile(
    r"^(?:PDFCreator\s*[:\-]?\s*)?(?P<stem>.+?)\.(?:pub|xlsx?|pptx?|docx?)$",
    re.IGNORECASE,
)

# Raw salvage: /Title and /CreationDate as PDF literal or hex strings.
_RAW_TITLE_RE = re.compile(rb"/Title\s*\(((?:[^()\\]|\\.)*)\)")
_RAW_TITLE_HEX_RE = re.compile(rb"/Title\s*<([0-9A-Fa-f\s]+)>")
_RAW_CREATIONDATE_RE = re.compile(rb"/CreationDate\s*\(((?:[^()\\]|\\.)*)\)")
_RAW_CREATIONDATE_HEX_RE = re.compile(rb"/CreationDate\s*<([0-9A-Fa-f\s]+)>")
_DATE_TEXT_RE = re.compile(r"D:?(\d{4})(\d{2})(\d{2})")

_OCTAL_RE = re.compile(rb"[0-7]{1,3}")
_PDF_LITERAL_ESCAPES = {
    b"n": "\n",
    b"r": "\r",
    b"t": "\t",
    b"b": "\b",
    b"f": "\f",
    b"(": "(",
    b")": ")",
    b"\\": "\\",
}


class PdfExtractor(Extractor):
    types = {"pdf"}

    def extract(self, path: str, size: int) -> Evidence:  # noqa: ARG002 - size unused, kept for contract parity
        ev = Evidence()
        if PdfReader is None:  # pragma: no cover - defensive, dep is pinned
            return ev
        try:
            with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
                raw = fh.read(_READ_CAP)
        except OSError:
            return ev
        if not raw:
            return ev

        idx = raw.find(b"%PDF-", 0, _HEADER_SCAN)
        body = raw[idx:] if idx != -1 else raw

        reader = _open_reader(body)
        if reader is None:
            ev.damaged = True
            _salvage_raw(body, ev)
            return ev

        encrypted = bool(_safe(lambda: reader.is_encrypted, False))
        if encrypted:
            _safe(lambda: reader.decrypt(""))

        _from_docinfo(reader, ev)
        if not ev.candidates:
            _from_xmp(reader, ev)
        if not ev.candidates and not encrypted:
            _from_first_page(reader, ev)

        return ev


EXTRACTOR = PdfExtractor()


# --------------------------------------------------------------------------
# pypdf plumbing
# --------------------------------------------------------------------------


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - pypdf raises broadly on malformed input
        return default


def _open_reader(body: bytes) -> "_PdfReaderType | None":
    try:
        reader = PdfReader(BytesIO(body), strict=False)
        len(reader.pages)  # force page-tree resolution now, not on first use
    except Exception:  # noqa: BLE001 - malformed PDFs raise a wide variety of errors
        return None
    return reader


def _from_docinfo(reader: "_PdfReaderType", ev: Evidence) -> None:
    info = _safe(lambda: reader.metadata)
    if info is None:
        return
    title = _safe(lambda: info.title)
    author = _safe(lambda: info.author)
    created = _safe(lambda: info.creation_date)
    if title:
        ev.fields.setdefault("title", title)
    if author:
        ev.fields.setdefault("author", author)
    if isinstance(created, datetime):
        ev.fields.setdefault("created", created.strftime("%Y-%m-%d"))
    _emit_authored_candidate(ev, title, created, "docinfo")


def _from_xmp(reader: "_PdfReaderType", ev: Evidence) -> None:
    xmp = _safe(lambda: reader.xmp_metadata)
    if xmp is None:
        return
    titles = _safe(lambda: xmp.dc_title)
    title = None
    if titles:
        title = titles.get("x-default") or next(iter(titles.values()), None)
    dates = _safe(lambda: xmp.dc_date)
    created = dates[0] if dates else None
    if title:
        ev.fields.setdefault("title", title)
    if isinstance(created, datetime):
        ev.fields.setdefault("created", created.strftime("%Y-%m-%d"))
    _emit_authored_candidate(ev, title, created, "xmp")


def _from_first_page(reader: "_PdfReaderType", ev: Evidence) -> None:
    num_pages = _safe(lambda: len(reader.pages), 0) or 0
    for i in range(min(num_pages, _MAX_PAGES)):
        text = _safe(lambda i=i: reader.pages[i].extract_text() or "", "")
        line = _headline_from_text(text)
        if line:
            ev.candidates.append(
                NameCandidate(
                    name=_truncate(line), confidence=BAND_MEDIUM, source="pdf-first-page-headline"
                )
            )
            return


# --------------------------------------------------------------------------
# Title cleanup / candidate emission (shared by DocInfo and XMP)
# --------------------------------------------------------------------------


def _clean_title(raw_title: str | None) -> tuple[str, str] | None:
    """Return ``(stem, kind)`` for a usable title, or ``None`` if junk.

    ``kind`` is ``"msword-inner"``, ``"wrapper-inner"``, or plain
    ``"title"`` — used to build the candidate's ``source`` string.
    """
    if not raw_title:
        return None
    title = raw_title.strip()
    if not title or title.lower() in _JUNK_TITLES:
        return None

    m = _MSWORD_WRAP_RE.match(title)
    if m:
        inner = m.group("stem").strip()
        if inner:
            return inner, "msword-inner"

    m = _GENERIC_WRAP_RE.match(title)
    if m:
        inner = m.group("stem").strip()
        if inner:
            return inner, "wrapper-inner"

    return title, "title"


def _emit_authored_candidate(
    ev: Evidence, raw_title: str | None, created: object, prefix: str
) -> bool:
    cleaned = _clean_title(raw_title)
    if cleaned is None:
        return False
    stem, kind = cleaned
    if kind != "title":
        ev.candidates.append(
            NameCandidate(name=_truncate(stem), confidence=BAND_HIGH, source=f"{prefix}-title-{kind}")
        )
        return True

    if isinstance(created, datetime):
        name = f"{created:%Y-%m-%d} {stem}"
        source = f"{prefix}-title-date"
    else:
        name = stem
        source = f"{prefix}-title"
    ev.candidates.append(NameCandidate(name=_truncate(name), confidence=BAND_HIGH, source=source))
    return True


# --------------------------------------------------------------------------
# First-page headline heuristic
# --------------------------------------------------------------------------


def _headline_from_text(text: str) -> str | None:
    lines = text.splitlines()
    best: tuple[bool, int, str] | None = None
    for i, raw_line in enumerate(lines):
        line = raw_line.strip()
        words = line.split()
        if len(words) < _HEADLINE_MIN_WORDS:
            continue
        alpha = sum(1 for c in line if c.isalpha())
        if alpha < len(line) * _HEADLINE_MIN_ALPHA_RATIO:
            continue
        next_line = lines[i + 1].strip() if i + 1 < len(lines) else ""
        headline_shape = len(line) < _HEADLINE_MAX_LEN and (
            not next_line or len(next_line) < _HEADLINE_MAX_LEN
        )
        candidate = (not headline_shape, i, line)
        if best is None or candidate < best:
            best = candidate
        if headline_shape:
            break
    return best[2] if best else None


# --------------------------------------------------------------------------
# Raw salvage (pypdf could not open the file at all)
# --------------------------------------------------------------------------


def _decode_pdf_literal(raw: bytes) -> str:
    out: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        c = raw[i : i + 1]
        if c == b"\\" and i + 1 < n:
            nxt = raw[i + 1 : i + 2]
            if nxt in _PDF_LITERAL_ESCAPES:
                out.append(_PDF_LITERAL_ESCAPES[nxt])
                i += 2
                continue
            m = _OCTAL_RE.match(raw[i + 1 : i + 4])
            if nxt.isdigit() and m:
                out.append(chr(int(m.group(), 8) & 0xFF))
                i += 1 + len(m.group())
                continue
            out.append(nxt.decode("latin-1", "replace"))
            i += 2
            continue
        out.append(c.decode("latin-1", "replace"))
        i += 1
    return "".join(out)


def _decode_pdf_hex(raw: bytes) -> str:
    hexstr = re.sub(rb"\s+", b"", raw)
    if len(hexstr) % 2:
        hexstr += b"0"
    try:
        data = bytes.fromhex(hexstr.decode("ascii"))
    except ValueError:
        return ""
    if data[:2] == b"\xfe\xff":
        try:
            return data[2:].decode("utf-16-be", "replace")
        except Exception:  # noqa: BLE001
            return ""
    return data.decode("latin-1", "replace")


def _raw_title(window: bytes) -> str | None:
    m = _RAW_TITLE_RE.search(window)
    if m:
        text = _decode_pdf_literal(m.group(1)).strip()
        if text:
            return text
    m = _RAW_TITLE_HEX_RE.search(window)
    if m:
        text = _decode_pdf_hex(m.group(1)).strip()
        if text:
            return text
    return None


def _raw_creation_date(window: bytes) -> datetime | None:
    text = None
    m = _RAW_CREATIONDATE_RE.search(window)
    if m:
        text = _decode_pdf_literal(m.group(1))
    else:
        m = _RAW_CREATIONDATE_HEX_RE.search(window)
        if m:
            text = _decode_pdf_hex(m.group(1))
    if not text:
        return None
    dm = _DATE_TEXT_RE.search(text)
    if not dm:
        return None
    y, mo, d = (int(g) for g in dm.groups())
    try:
        return datetime(y, mo, d)
    except ValueError:
        return None


def _salvage_raw(body: bytes, ev: Evidence) -> None:
    window = body[:_SALVAGE_SCAN]
    raw_title = _raw_title(window)
    if raw_title is None:
        return
    cleaned = _clean_title(raw_title)
    if cleaned is None:
        return
    stem, kind = cleaned
    ev.fields.setdefault("title", raw_title)
    if kind != "title":
        name = stem
        source = f"salvage-title-{kind}"
    else:
        created = _raw_creation_date(window)
        if created is not None:
            ev.fields.setdefault("created", created.strftime("%Y-%m-%d"))
            name = f"{created:%Y-%m-%d} {stem}"
            source = "salvage-title-date"
        else:
            name = stem
            source = "salvage-title"
    ev.candidates.append(NameCandidate(name=_truncate(name), confidence=BAND_LOW, source=source))


# --------------------------------------------------------------------------
# Stem formatting
# --------------------------------------------------------------------------


def _truncate(name: str) -> str:
    collapsed = " ".join(name.split())
    if len(collapsed) <= _STEM_MAX:
        return collapsed
    truncated = collapsed[:_STEM_MAX]
    if " " in truncated:
        truncated = truncated.rsplit(" ", 1)[0]
    return truncated
