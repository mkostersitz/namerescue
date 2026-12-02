"""Filename sanitization. Single authoritative implementation (SPEC 4.6).

Turns a raw candidate stem into a Windows-and-POSIX-safe filename stem:
strips illegal/control characters, collapses whitespace, trims leading and
trailing dots/spaces, avoids reserved device names, normalizes to NFC, and
caps length so the full destination path stays under a limit.
"""

from __future__ import annotations

import re
import unicodedata

# Characters illegal in Windows filenames.
_ILLEGAL = r'<>:"/\\|?*'
_ILLEGAL_RE = re.compile(f"[{re.escape(_ILLEGAL)}]")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_WS_RE = re.compile(r"\s+")

# Reserved DOS device names (case-insensitive, with or without extension).
_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}

# Cap the full destination path; leave headroom for directory + extension.
MAX_PATH = 240
DEFAULT_STEM_MAX = 120


def sanitize_stem(
    stem: str,
    *,
    dir_len: int = 0,
    ext_len: int = 5,
    fallback: str = "unnamed",
) -> str:
    """Return a safe filename stem (no extension).

    ``dir_len`` is the length of the destination directory path (including
    trailing separator); the stem is capped so ``dir_len + stem + ext`` stays
    under :data:`MAX_PATH`.
    """
    s = unicodedata.normalize("NFC", stem)
    s = _CONTROL_RE.sub("", s)
    s = _ILLEGAL_RE.sub(" ", s)
    s = _WS_RE.sub(" ", s).strip()
    # Trim trailing/leading dots and spaces (Windows drops trailing ones).
    s = s.strip(" .")

    if not s:
        return fallback

    # Reserved device name check on the leading token.
    if s.split(".", 1)[0].lower() in _RESERVED:
        s = f"_{s}"

    # Length cap: keep the path under MAX_PATH, and never exceed a sane stem.
    budget = min(DEFAULT_STEM_MAX, MAX_PATH - dir_len - ext_len)
    budget = max(8, budget)
    if len(s) > budget:
        s = s[:budget].strip(" .")
        if not s:
            return fallback
    return s


def sanitize_rel_dir(rel: str) -> str:
    """Return a safe *relative* directory path (POSIX separators) from ``rel``.

    Each component is sanitized like a filename stem. Empty parts, ``.`` and
    ``..`` are dropped, and drive letters / leading separators can never
    survive, so the result can only descend below whatever base it is joined
    to -- plan.csv is user-editable and must not be able to escape it.
    """
    parts: list[str] = []
    for comp in re.split(r"[/\\]+", rel or ""):
        if comp in ("", ".", ".."):
            continue
        parts.append(sanitize_stem(comp, dir_len=0, ext_len=0, fallback="_"))
    return "/".join(parts)
