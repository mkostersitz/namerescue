"""Extractor: email (eml, msg).

Two very different container formats share this module because the frozen
plugin contract is ``extract(path, size) -> Evidence`` with no type hint
passed in — the extractor must self-sniff. Dispatch is by magic bytes: OLE
compound-file signature -> ``.msg`` (Outlook), everything else -> ``.eml``
(RFC 5322 text).

eml path: stdlib ``email`` (``policy=default``) decodes RFC 2047
encoded-words and folds automatically. If the strict parse finds none of
Subject/From/Date (typical when recovery tools glue binary garbage in front
of real headers), fall back to a tolerant regex scrape of the same window
and mark ``damaged=True``.

msg path: read the three Outlook property streams directly via ``olefile``
(no ``extract-msg`` dependency — see ``docs/extractors/email_msg.md`` for
why). If the OLE structure can't be navigated or none of the properties are
found, fall back to a raw UTF-16LE text-run scan and mark ``damaged=True``.

Read caps: 512 KB head for eml; 4 MB for msg (property streams are tiny,
but the cap bounds the raw-scan fallback on a large damaged file).
"""

from __future__ import annotations

import email
import email.policy
import email.utils
import re
from datetime import datetime, timezone
from email.header import decode_header

from ..core.plugin import BAND_LOW, BAND_MEDIUM, Evidence, Extractor, NameCandidate

try:
    import olefile
except ImportError:  # pragma: no cover - dependency is pinned and installed
    olefile = None

_EML_READ_CAP = 512 * 1024
_MSG_READ_CAP = 4 * 1024 * 1024
_STEM_MAX = 140

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

# Reply/forward chain prefixes: Re, Fw, Fwd, Aw (German), Sv (Scandinavian).
_REPLY_PREFIX_RE = re.compile(r"^\s*(?:re|fw|fwd|aw|sv)\s*:\s*", re.IGNORECASE)
_LIST_TAG_RE = re.compile(r"^\s*\[[^\[\]]{1,40}\]\s*")

_HDR_SCRAPE_RE = re.compile(
    rb"^[ \t]*(Subject|Date|From)[ \t]*:[ \t]*(.+?)[ \t]*\r?$",
    re.MULTILINE | re.IGNORECASE,
)

# UTF-16LE ASCII text runs (byte, 0x00 repeated) - used to salvage a msg
# subject when the OLE structure itself can't be navigated.
_WIDE_RUN_RE = re.compile(rb"(?:[\x20-\x7e]\x00){6,}")
_HEX_ONLY_RE = re.compile(r"[0-9A-Fa-f_.\s]+")

_DATE_FALLBACK_RE = re.compile(rb"\d{1,2} \w{3} \d{4}")

# FILETIME: 100 ns ticks since 1601-01-01, vs. Unix epoch 1970-01-01.
_FILETIME_EPOCH_DELTA = 116444736000000000


# --------------------------------------------------------------------------
# Shared helpers (subject/from/date cleanup, name building, banding)
# --------------------------------------------------------------------------


def _clean_subject(raw: str) -> str:
    """Collapse Re/Fw/Aw/Sv chains to a single ``Re`` prefix and drop leading
    mailing-list ``[tag]`` segments (only when text remains after removal)."""
    subject = " ".join(raw.split())
    replied = False
    changed = True
    while changed:
        changed = False
        stripped = _REPLY_PREFIX_RE.sub("", subject, count=1)
        if stripped != subject:
            subject = stripped.strip()
            replied = True
            changed = True
            continue
        m = _LIST_TAG_RE.match(subject)
        if m:
            remainder = subject[m.end():].strip()
            if remainder:
                subject = remainder
                changed = True
    if replied:
        subject = f"Re {subject}".strip() if subject else "Re"
    return subject


def _clean_from(raw: str) -> tuple[str, str]:
    """Return (display_name_or_local_part, addr)."""
    display, addr = email.utils.parseaddr(raw)
    display = display.strip()
    addr = addr.strip()
    if display:
        return display, addr
    if addr:
        return addr.split("@", 1)[0], addr
    return "", ""


def _parse_date(raw: str) -> datetime | None:
    try:
        dt = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError, OverflowError):
        dt = None
    if dt is not None:
        return dt
    m = _DATE_FALLBACK_RE.search(raw.encode("utf-8", "replace"))
    if m:
        try:
            return datetime.strptime(m.group().decode("ascii"), "%d %b %Y")
        except ValueError:
            return None
    return None


def _build_name(date: datetime | None, from_disp: str, subject: str) -> str | None:
    """Target shape: "{date} {from} - {subject}", degrading gracefully."""
    parts = []
    if date is not None:
        try:
            parts.append(date.strftime("%Y-%m-%d"))
        except (ValueError, OSError):
            pass
    if from_disp:
        parts.append(from_disp)
    header = " ".join(parts)
    if subject and header:
        name = f"{header} - {subject}"
    elif subject:
        name = subject
    elif header:
        name = header
    else:
        return None
    name = name.strip()
    if len(name) > _STEM_MAX:
        name = name[:_STEM_MAX].rstrip()
    return name or None


def _band_for(has_subject: bool, has_date: bool, has_from: bool) -> float:
    """High >=.85 (full/partial authored header set), Medium (subject only),
    Low (only date/from survived, no subject content at all)."""
    if has_subject and has_date and has_from:
        return 0.92
    if has_subject and (has_date or has_from):
        return 0.87
    if has_subject:
        return 0.6
    if has_date or has_from:
        return BAND_LOW + 0.1
    return 0.0


# --------------------------------------------------------------------------
# eml (RFC 5322)
# --------------------------------------------------------------------------


def _hget(msg: email.message.Message, name: str) -> str:
    try:
        value = msg.get(name)
    except Exception:  # noqa: BLE001 - malformed header must not crash extraction
        return ""
    if value is None:
        return ""
    try:
        return str(value).strip()
    except Exception:  # noqa: BLE001
        return ""


def _parse_eml_strict(raw: bytes) -> tuple[str, str, str, str] | None:
    """Return (subject, from, date, to) raw header strings via stdlib
    ``email``, or None if none of subject/from/date were found (signals the
    caller to fall back to a tolerant scrape)."""
    try:
        msg = email.message_from_bytes(raw, policy=email.policy.default)
    except Exception:  # noqa: BLE001 - corrupt input is the normal case
        return None
    subject_raw = _hget(msg, "Subject")
    from_raw = _hget(msg, "From")
    date_raw = _hget(msg, "Date")
    to_raw = _hget(msg, "To")
    if not subject_raw and not from_raw and not date_raw:
        return None
    return subject_raw, from_raw, date_raw, to_raw


def _scrape_headers(raw: bytes) -> dict[str, str]:
    """Tolerant regex scan for Subject/Date/From lines anywhere in ``raw``,
    used when recovery tools glue fragments and the real headers aren't at
    offset 0 (so the strict RFC 5322 parser finds nothing)."""
    found: dict[str, str] = {}
    for m in _HDR_SCRAPE_RE.finditer(raw):
        key = m.group(1).decode("ascii", "replace").lower()
        if key in found:
            continue
        value = m.group(2).decode("utf-8", "replace")
        try:
            parts = decode_header(value)
            value = "".join(
                part.decode(enc or "utf-8", "replace") if isinstance(part, bytes) else part
                for part, enc in parts
            )
        except Exception:  # noqa: BLE001 - best-effort decode only
            pass
        found[key] = value.strip()
        if len(found) == 3:  # subject, date, from all located
            break
    return found


def _extract_eml(path: str) -> Evidence:
    ev = Evidence()
    try:
        with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
            raw = fh.read(_EML_READ_CAP)
    except OSError:
        return ev
    if not raw:
        return ev

    strict = _parse_eml_strict(raw)
    if strict is not None:
        subject_raw, from_raw, date_raw, to_raw = strict
        subject = _clean_subject(subject_raw) if subject_raw else ""
        from_disp, from_addr = _clean_from(from_raw) if from_raw else ("", "")
        to_disp, _to_addr = _clean_from(to_raw) if to_raw else ("", "")
        date = _parse_date(date_raw) if date_raw else None
        source = "eml-header"
    else:
        scraped = _scrape_headers(raw)
        if not scraped:
            return ev
        subject = _clean_subject(scraped["subject"]) if scraped.get("subject") else ""
        from_disp, from_addr = _clean_from(scraped["from"]) if scraped.get("from") else ("", "")
        to_disp = ""
        date = _parse_date(scraped["date"]) if scraped.get("date") else None
        ev.damaged = True
        source = "eml-scrape"

    if subject:
        ev.fields["subject"] = subject
    if from_disp:
        ev.fields["from"] = from_disp
    if from_addr:
        ev.fields["from_addr"] = from_addr
    if to_disp:
        ev.fields["to"] = to_disp
    if date is not None:
        ev.fields["date"] = date.strftime("%Y-%m-%d")

    name = _build_name(date, from_disp, subject)
    if name:
        if source == "eml-scrape":
            confidence = BAND_MEDIUM + 0.05  # forced Medium: tolerant/damaged salvage
        else:
            confidence = _band_for(bool(subject), date is not None, bool(from_disp))
        if confidence > 0:
            ev.candidates.append(NameCandidate(name=name, confidence=confidence, source=source))
    return ev


# --------------------------------------------------------------------------
# msg (OLE / Outlook)
# --------------------------------------------------------------------------


def _get_string_prop(ole: "olefile.OleFileIO", tag: str) -> str | None:
    for suffix, encoding in (("001F", "utf-16-le"), ("001E", "cp1252")):
        name = f"__substg1.0_{tag}{suffix}"
        try:
            if not ole.exists(name):
                continue
            data = ole.openstream(name).read()
        except Exception:  # noqa: BLE001 - a single bad stream must not abort extraction
            continue
        text = data.decode(encoding, "replace").rstrip("\x00").strip()
        if text:
            return text
    return None


def _get_filetime_prop(ole: "olefile.OleFileIO", tag: str) -> datetime | None:
    name = f"__substg1.0_{tag}0040"
    try:
        if not ole.exists(name):
            return None
        data = ole.openstream(name).read()
    except Exception:  # noqa: BLE001
        return None
    if len(data) < 8:
        return None
    ticks = int.from_bytes(data[:8], "little")
    unix_ticks = ticks - _FILETIME_EPOCH_DELTA
    if unix_ticks < 0:
        return None
    seconds = unix_ticks / 10_000_000
    try:
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _extract_msg_properties(path: str) -> Evidence | None:
    """Return Evidence built from OLE property streams, or None if the OLE
    structure couldn't be navigated / nothing useful was found (caller then
    tries the raw-byte fallback)."""
    if olefile is None:
        return None
    ole = None
    try:
        ole = olefile.OleFileIO(path)
        subject = _get_string_prop(ole, "0037")
        sender = _get_string_prop(ole, "0C1A")
        to = _get_string_prop(ole, "0E04")
        submit = _get_filetime_prop(ole, "0039")
    except Exception:  # noqa: BLE001 - malformed OLE structure is the normal case
        return None
    finally:
        if ole is not None:
            try:
                ole.close()
            except Exception:  # noqa: BLE001
                pass

    if not subject and not sender and submit is None:
        return None

    ev = Evidence()
    subject_clean = _clean_subject(subject) if subject else ""
    if subject_clean:
        ev.fields["subject"] = subject_clean
    if sender:
        ev.fields["from"] = sender
    if to:
        ev.fields["to"] = to
    if submit is not None:
        ev.fields["date"] = submit.strftime("%Y-%m-%d")

    name = _build_name(submit, sender or "", subject_clean)
    if name:
        confidence = _band_for(bool(subject_clean), submit is not None, bool(sender))
        if confidence > 0:
            ev.candidates.append(
                NameCandidate(name=name, confidence=confidence, source="msg-properties")
            )
    return ev


def _msg_raw_scan(path: str) -> Evidence:
    """Tolerant fallback: scan raw bytes for UTF-16LE text runs and use the
    longest plausible one as a subject-shaped candidate. Used when the OLE
    directory/FAT structure is too damaged for ``olefile`` to navigate."""
    ev = Evidence()
    try:
        with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
            blob = fh.read(_MSG_READ_CAP)
    except OSError:
        return ev
    if not blob:
        return ev

    found: list[str] = []
    for m in _WIDE_RUN_RE.finditer(blob):
        text = m.group().decode("utf-16-le", "replace").strip("\x00").strip()
        if not text:
            continue
        low = text.lower()
        if "substg" in low or "properties_version" in low or "nameid" in low:
            continue
        if low in ("root entry", "root"):
            continue
        if _HEX_ONLY_RE.fullmatch(text):
            continue
        found.append(text)
    if not found:
        return ev

    subject = _clean_subject(max(found, key=len))
    if not subject:
        return ev
    ev.fields["subject"] = subject
    ev.damaged = True
    name = _build_name(None, "", subject)
    if name:
        ev.candidates.append(
            NameCandidate(name=name, confidence=BAND_MEDIUM + 0.05, source="msg-raw-scan")
        )
    return ev


def _extract_msg(path: str) -> Evidence:
    ev = _extract_msg_properties(path)
    if ev is not None:
        return ev
    return _msg_raw_scan(path)


# --------------------------------------------------------------------------
# Dispatch
# --------------------------------------------------------------------------


class EmailExtractor(Extractor):
    types = {"eml", "msg"}

    def extract(self, path: str, size: int) -> Evidence:  # noqa: ARG002 - size unused, caps self-bound
        try:
            with open(path, "rb") as fh:  # noqa: PTH123 - stdlib open is fine here
                head = fh.read(8)
        except OSError:
            return Evidence()

        try:
            if head[:8] == _OLE_MAGIC:
                return _extract_msg(path)
            return _extract_eml(path)
        except Exception:  # noqa: BLE001 - contract: extract() never raises
            return Evidence()


EXTRACTOR = EmailExtractor()
