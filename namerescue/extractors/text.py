"""Text-family extractor: txt, csv, html, md, json, xml.

Replaces the WP-00 reference ``text.py`` (txt-only). All six types share one
module because the pipeline hands every file to a *single* extractor per
type, but this extractor's ``extract()`` is never told which of the six
canonical types triggered the call (the frozen contract is ``extract(path,
size)``, see ``namerescue/core/plugin.py``) -- so subtype is re-derived from
content, independently of whatever ``identify`` decided.

Read cap: first 256 KB only (``_READ_CAP``), never the whole file. Decoding
tries, in order: BOM sniff, ``charset-normalizer`` detection, then a last
resort UTF-8 decode with ``errors="replace"``. A heavy replacement-character
ratio (> 10 %) marks ``Evidence.damaged = True``.

All parsing here is regex/heuristic and hand-rolled, not strict parsers:
recovered files are routinely truncated mid-tag/mid-object, and a strict
parser would just raise where a tolerant scan can still salvage a prefix.
Never raises; on total failure returns an empty ``Evidence()``.
"""

from __future__ import annotations

import csv as _csv
import html as _html
import io
import re

from charset_normalizer import from_bytes

from ..core.plugin import BAND_HIGH, BAND_LOW, BAND_MEDIUM, Evidence, Extractor, NameCandidate

_READ_CAP = 256 * 1024
_STEM_MAX = 64
_MAX_JSON_KEYS = 8

_BOMS: tuple[tuple[bytes, str], ...] = (
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xff\xfe\x00\x00", "utf-32-le"),
    (b"\x00\x00\xfe\xff", "utf-32-be"),
    (b"\xff\xfe", "utf-16-le"),
    (b"\xfe\xff", "utf-16-be"),
)

_LOG_TS_RE = re.compile(r"^\[?\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?")
_MD_HEADING_RE = re.compile(r"(?m)^#{1,6}\s+(.+?)\s*#*\s*$")
_MD_SETEXT_RE = re.compile(r"(?m)^([^\n]+)\n=+\s*$")
_MD_FRONT_MATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(\r?\n|\Z)", re.DOTALL)
_MD_TITLE_LINE_RE = re.compile(r"(?im)^title:\s*[\"']?(.+?)[\"']?\s*$")
_TAG_RE = re.compile(r"<[^>]+>")
_HTML_TITLE_RE = re.compile(r"<title[^>]*>(.*?)(</title>|\Z)", re.IGNORECASE | re.DOTALL)
_HTML_H1_RE = re.compile(r"<h1[^>]*>(.*?)(</h1>|\Z)", re.IGNORECASE | re.DOTALL)
_GENERIC_HTML_TITLES = {"untitled", "untitled document", "index of /", "new tab", "home"}
_BARE_DOMAIN_RE = re.compile(r"\A(https?://)?(www\.)?[\w-]+(\.[\w-]+)+/?\Z", re.IGNORECASE)
_XML_DECL_RE = re.compile(r"<\?.*?\?>", re.DOTALL)
_XML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_XML_DOCTYPE_RE = re.compile(r"<!DOCTYPE[^>]*>", re.IGNORECASE)
_XML_ROOT_RE = re.compile(r"<(?:[A-Za-z_][\w.\-]*:)?([A-Za-z_][\w.\-]*)\b")
_XML_TITLE_ATTR_RE = re.compile(r'\btitle\s*=\s*"([^"]{1,80})"', re.IGNORECASE)
_JSON_TITLE_KEYS = ("title", "name", "project", "description")


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------


def _clip(text: str, max_len: int = _STEM_MAX) -> str:
    """Clip ``text`` to ``max_len`` chars on a word boundary."""
    stripped = text.strip()
    if len(stripped) <= max_len:
        return stripped
    head = stripped[:max_len]
    if " " in head:
        head = head.rsplit(" ", 1)[0]
    return head.strip()


def _alnum_ratio(text: str) -> float:
    if not text:
        return 0.0
    hits = sum(1 for c in text if c.isalnum() or c.isspace())
    return hits / len(text)


def _first_wordy_line(text: str) -> str | None:
    """First line with >= 3 words and >= 60 % alnum/space ratio, clipped."""
    for line in text.splitlines():
        candidate = line.strip()
        words = candidate.split()
        if len(words) >= 3 and _alnum_ratio(candidate) >= 0.6:
            return _clip(candidate)
    return None


def _looks_like_log(lines: list[str]) -> bool:
    sample = [ln for ln in lines if ln.strip()][:20]
    if len(sample) < 3:
        return False
    hits = sum(1 for ln in sample if _LOG_TS_RE.match(ln.strip()))
    return hits / len(sample) >= 0.6


def _first_timestamp(lines: list[str]) -> str:
    for ln in lines:
        m = _LOG_TS_RE.match(ln.strip())
        if m:
            return m.group(0).lstrip("[")
    return ""


def _clean_html_text(fragment: str) -> str:
    unescaped = _html.unescape(_TAG_RE.sub(" ", fragment))
    return re.sub(r"\s+", " ", unescaped).strip()


def _is_numeric(cell: str) -> bool:
    try:
        float(cell)
    except ValueError:
        return False
    return True


# --------------------------------------------------------------------------
# Decoding
# --------------------------------------------------------------------------


def _decode(raw: bytes) -> tuple[str, str, bool]:
    """Decode ``raw``: BOM sniff -> charset-normalizer -> UTF-8 last resort.

    Returns ``(text, encoding_label, damaged)``; ``damaged`` is True when the
    decoded text is more than 10 % replacement characters.
    """
    encoding: str | None = None
    text: str | None = None

    for bom, enc in _BOMS:
        if raw.startswith(bom):
            try:
                text = raw.decode(enc, errors="replace")
                encoding = enc
            except (LookupError, UnicodeError):
                text = None
            else:
                # "utf-16-le"/"-be"/"utf-32-*" codecs don't consume a BOM the
                # way "utf-8-sig" does -- strip the leading marker ourselves.
                if text.startswith("﻿"):
                    text = text[1:]
            break

    if text is None:
        try:
            match = from_bytes(raw).best()
        except Exception:  # noqa: BLE001 - detector must never abort extraction
            match = None
        if match is not None:
            try:
                text = str(match)
                encoding = match.encoding or "utf-8"
            except Exception:  # noqa: BLE001 - fall through to last resort
                text = None

    if text is None:
        encoding = "utf-8"
        text = raw.decode("utf-8", errors="replace")

    ratio = (text.count("�") / len(text)) if text else 0.0
    return text, encoding or "utf-8", ratio > 0.10


# --------------------------------------------------------------------------
# JSON (tolerant, truncation-safe, hand-rolled -- not ``json.loads``)
# --------------------------------------------------------------------------


def _scan_json_top_level(text: str) -> tuple[str | None, list[str]]:
    """Best-effort top-level ``kind`` ("object"/"array") and key names.

    Single forward pass tracking string/escape state and container depth;
    stops cleanly at the end of ``text`` so a mid-object truncation still
    yields whatever complete ``"key":`` pairs were seen before the cut.
    """
    i, n = 0, len(text)
    while i < n and text[i].isspace():
        i += 1
    if i >= n or text[i] not in "{[":
        return None, []

    top_kind = "object" if text[i] == "{" else "array"
    harvest_depth = 1 if top_kind == "object" else 2
    stack = [text[i]]
    i += 1

    keys: list[str] = []
    in_string = False
    escape = False
    pending_key: str | None = None
    stop_harvest = False

    while i < n:
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
                if pending_key is not None:
                    j = i + 1
                    while j < n and text[j].isspace():
                        j += 1
                    if j < n and text[j] == ":" and len(stack) == harvest_depth and not stop_harvest:
                        keys.append(pending_key)
                        if len(keys) >= _MAX_JSON_KEYS:
                            break
                    pending_key = None
            elif pending_key is not None:
                pending_key += ch
            i += 1
            continue
        if ch == '"':
            in_string = True
            pending_key = ""
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            closing_from = len(stack)
            if stack:
                stack.pop()
            if top_kind == "array" and closing_from == 2:
                stop_harvest = True
            if not stack:
                break
        i += 1
    return top_kind, keys


def _json_title_value(text: str) -> str | None:
    for key in _JSON_TITLE_KEYS:
        m = re.search(rf'"{key}"\s*:\s*"((?:[^"\\]|\\.){{1,80}}?)"', text, re.IGNORECASE)
        if m:
            value = m.group(1).strip()
            if value:
                return value
    return None


def _extract_json(text: str, ev: Evidence) -> None:
    top_kind, keys = _scan_json_top_level(text)
    if keys:
        ev.fields["json_keys"] = ",".join(keys)
    if top_kind is None:
        return

    if top_kind == "object":
        title = _json_title_value(text)
        if title:
            ev.candidates.append(
                NameCandidate(_clip(title), BAND_MEDIUM + 0.05, "json-title-value")
            )
            return
        if keys:
            stem = _clip("data " + " ".join(keys[:3]))
            ev.candidates.append(NameCandidate(stem, BAND_MEDIUM + 0.05, "json-keys"))
    elif top_kind == "array" and keys:
        stem = _clip("data " + " ".join(keys[:3]))
        ev.candidates.append(NameCandidate(stem, BAND_MEDIUM + 0.05, "json-array-keys"))


# --------------------------------------------------------------------------
# CSV
# --------------------------------------------------------------------------


def _sniff_delimiter(text: str) -> str | None:
    sample = text[:4096]
    try:
        dialect = _csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except _csv.Error:
        pass
    else:
        return dialect.delimiter

    lines = [ln for ln in sample.splitlines() if ln.strip()][:5]
    if len(lines) < 2:
        return None
    for delim in (",", ";", "\t", "|"):
        counts = [ln.count(delim) for ln in lines]
        if counts[0] >= 1 and len(set(counts)) == 1:
            return delim
    return None


def _looks_like_csv(text: str) -> bool:
    return _sniff_delimiter(text) is not None


def _extract_csv(text: str, ev: Evidence) -> None:
    delim = _sniff_delimiter(text)
    if delim is None:
        return
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return
    try:
        cells = next(_csv.reader(io.StringIO(lines[0]), delimiter=delim))
    except _csv.Error:
        cells = lines[0].split(delim)
    cells = [c.strip() for c in cells if c.strip()]
    if not cells:
        return

    numeric = sum(1 for c in cells if _is_numeric(c))
    ev.fields["columns"] = ",".join(cells)
    ev.fields["delimiter"] = delim
    ev.fields["approx_rows"] = str(max(len(lines) - 1, 0))
    if numeric > len(cells) / 2:
        return  # first row looks like data, not a header -- skip the name candidate

    cols = [c[:20] for c in cells[:3]]
    stem = _clip("table " + " ".join(cols))
    ev.candidates.append(NameCandidate(stem, BAND_MEDIUM + 0.05, "csv-header"))


# --------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------


def _is_generic_html_title(title: str) -> bool:
    low = title.lower().strip().rstrip("/")
    if low in _GENERIC_HTML_TITLES or low.startswith("index of"):
        return True
    return bool(_BARE_DOMAIN_RE.match(title.strip()))


def _extract_html(text: str, ev: Evidence) -> None:
    m = _HTML_TITLE_RE.search(text)
    if m:
        title = _clean_html_text(m.group(1))
        if title and not _is_generic_html_title(title):
            ev.fields["html_title"] = title
            ev.candidates.append(NameCandidate(_clip(title), BAND_HIGH, "html-title"))
            return

    m = _HTML_H1_RE.search(text)
    if m:
        h1 = _clean_html_text(m.group(1))
        if h1:
            ev.candidates.append(NameCandidate(_clip(h1), BAND_MEDIUM + 0.1, "html-h1"))
            return

    visible = _clean_html_text(text)
    line = _first_wordy_line(visible)
    if line:
        ev.candidates.append(NameCandidate(line, BAND_LOW + 0.05, "html-text"))


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------


def _extract_md(text: str, ev: Evidence) -> None:
    stripped = text.lstrip("﻿ \t\r\n")

    fm = _MD_FRONT_MATTER_RE.match(stripped)
    if fm:
        tm = _MD_TITLE_LINE_RE.search(fm.group(1))
        if tm:
            title = tm.group(1).strip()
            if title:
                ev.fields["front_matter_title"] = title
                ev.candidates.append(NameCandidate(_clip(title), BAND_HIGH, "md-front-matter-title"))
                return

    m = _MD_HEADING_RE.search(stripped)
    if m and m.group(1).strip():
        ev.candidates.append(
            NameCandidate(_clip(m.group(1).strip()), BAND_MEDIUM + 0.2, "md-heading")
        )
        return

    m = _MD_SETEXT_RE.search(stripped)
    if m and m.group(1).strip():
        ev.candidates.append(
            NameCandidate(_clip(m.group(1).strip()), BAND_MEDIUM + 0.2, "md-heading")
        )
        return

    line = _first_wordy_line(stripped)
    if line:
        ev.candidates.append(NameCandidate(line, BAND_LOW + 0.05, "md-first-line"))


# --------------------------------------------------------------------------
# XML
# --------------------------------------------------------------------------


def _extract_xml(text: str, ev: Evidence) -> None:
    stripped = _XML_DOCTYPE_RE.sub("", _XML_COMMENT_RE.sub("", _XML_DECL_RE.sub("", text)))
    m = _XML_ROOT_RE.search(stripped)
    if not m:
        return
    root = m.group(1)
    ev.fields["xml_root"] = root

    title_val: str | None = None
    tag_m = re.search(
        r"<(?:[A-Za-z_][\w.\-]*:)?(title|name)\b[^>]*>(.*?)(</(?:[A-Za-z_][\w.\-]*:)?\1>|\Z)",
        stripped,
        re.IGNORECASE | re.DOTALL,
    )
    if tag_m:
        title_val = _clean_html_text(tag_m.group(2))
    if not title_val:
        attr_m = _XML_TITLE_ATTR_RE.search(stripped)
        if attr_m:
            title_val = attr_m.group(1).strip()

    if title_val:
        stem = _clip(f"{root} {title_val}")
        ev.candidates.append(NameCandidate(stem, BAND_MEDIUM + 0.05, "xml-root-title"))
    else:
        ev.candidates.append(NameCandidate(_clip(root), BAND_LOW + 0.1, "xml-root"))


# --------------------------------------------------------------------------
# Plain text
# --------------------------------------------------------------------------


def _extract_txt(text: str, ev: Evidence) -> None:
    lines = text.splitlines()

    if _looks_like_log(lines):
        ts = _first_timestamp(lines)
        stem = _clip(f"log {ts}") if ts else "log"
        ev.candidates.append(NameCandidate(stem, BAND_MEDIUM, "txt-log"))
        return

    for i, raw_line in enumerate(lines):
        candidate = raw_line.strip()
        words = candidate.split()
        if len(words) < 3 or _alnum_ratio(candidate) < 0.6:
            continue
        stem = _clip(candidate)
        ev.fields["first_line"] = stem
        confidence = BAND_LOW + 0.2  # 0.35 -- WP-00 compat: keep source/band stable
        next_blank = (i + 1 >= len(lines)) or (not lines[i + 1].strip())
        looks_like_title = (
            len(candidate) <= 40
            and not candidate.endswith((".", ",", ";", ":", "!", "?"))
            and next_blank
        )
        if looks_like_title:
            confidence = BAND_MEDIUM
        ev.candidates.append(NameCandidate(stem, confidence, "txt-first-line"))
        return


# --------------------------------------------------------------------------
# Subtype classification (extract() is never told the identified type)
# --------------------------------------------------------------------------


def _classify(stripped: str) -> str:
    head = stripped[:1024]
    low = head.lower()

    if low.startswith("<?xml"):
        return "html" if ("<html" in low[:400] or "<!doctype html" in low[:400]) else "xml"
    if low.startswith("<!doctype html") or low.startswith("<html") or "<html" in low[:200]:
        return "html"
    if head[:1] in "{[":
        return "json"
    if head.startswith("---") and _MD_FRONT_MATTER_RE.match(stripped):
        return "md"
    if _looks_like_csv(stripped):
        return "csv"
    if _MD_HEADING_RE.search(head) or _MD_SETEXT_RE.search(head):
        return "md"
    return "txt"


_DISPATCH = {
    "html": _extract_html,
    "xml": _extract_xml,
    "json": _extract_json,
    "csv": _extract_csv,
    "md": _extract_md,
    "txt": _extract_txt,
}


class TextExtractor(Extractor):
    types = {"txt", "csv", "html", "md", "json", "xml"}

    def extract(self, path: str, size: int) -> Evidence:
        ev = Evidence()
        try:
            with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
                raw = fh.read(_READ_CAP)
        except OSError:
            return ev
        if not raw:
            return ev

        try:
            text, encoding, damaged = _decode(raw)
            ev.fields["encoding"] = encoding
            ev.damaged = damaged
            if not text.strip():
                return ev

            stripped = text.lstrip("﻿ \t\r\n")
            kind = _classify(stripped)
            _DISPATCH[kind](text, ev)

            if not ev.candidates and kind != "txt":
                # Best-effort salvage: the subtype-specific path found nothing
                # usable (e.g. xml with no title, csv header all-numeric) but
                # there may still be a plain readable line worth surfacing.
                line = _first_wordy_line(text)
                if line:
                    ev.candidates.append(NameCandidate(line, BAND_LOW + 0.05, f"{kind}-fallback-line"))
        except Exception:  # noqa: BLE001 - extractors must never raise
            ev.damaged = True
        return ev


EXTRACTOR = TextExtractor()
