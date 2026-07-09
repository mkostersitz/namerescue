"""Local, code-generated fixtures for ``tests/extractors/test_text.py``.

Self-contained on purpose: WP-08 fixtures live only here, not in the shared
``tests/fixtures/make_fixtures.py`` (that module is common ground for every
extractor WP and is intentionally left untouched). Everything below is
generated at runtime from stdlib primitives, deterministic where randomness
is used, and well under 50 KB.
"""

from __future__ import annotations

import json
import random


def make_txt(text: str) -> bytes:
    return text.encode("utf-8")


def make_log_txt(n: int = 50, start_hour: int = 12) -> bytes:
    lines = [
        f"2023-01-02 {start_hour:02d}:{i % 60:02d}:00 worker-{i} processed a recovered item"
        for i in range(n)
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def make_html(
    *,
    title: str | None = None,
    h1: str | None = None,
    body: str = "Some ordinary visible page text goes here today.",
) -> bytes:
    head = f"<title>{title}</title>" if title is not None else ""
    h1_tag = f"<h1>{h1}</h1>" if h1 is not None else ""
    doc = f"<html><head>{head}</head><body>{h1_tag}<p>{body}</p></body></html>"
    return doc.encode("utf-8")


def make_md_front_matter(title: str, body: str = "Body text follows.") -> bytes:
    doc = f"---\ntitle: {title}\nauthor: recovered\n---\n\n# Ignored Heading\n\n{body}\n"
    return doc.encode("utf-8")


def make_md_heading(heading: str, body: str = "Body text follows here.") -> bytes:
    doc = f"# {heading}\n\n{body}\n"
    return doc.encode("utf-8")


def make_md_setext(heading: str, body: str = "Body text follows here.") -> bytes:
    doc = f"{heading}\n{'=' * max(len(heading), 3)}\n\n{body}\n"
    return doc.encode("utf-8")


def make_csv(header: list[str], rows: list[list[str]], delim: str = ",") -> bytes:
    lines = [delim.join(header)] + [delim.join(r) for r in rows]
    return ("\n".join(lines) + "\n").encode("utf-8")


def make_json_object(obj: dict) -> bytes:
    return json.dumps(obj).encode("utf-8")


def make_json_array(items: list) -> bytes:
    return json.dumps(items).encode("utf-8")


def make_xml(root: str, *, title: str | None = None, extra: str = "<row/>") -> bytes:
    title_el = f"<title>{title}</title>" if title is not None else ""
    doc = f"<?xml version='1.0' encoding='UTF-8'?><{root}>{title_el}{extra}</{root}>"
    return doc.encode("utf-8")


def make_utf16le_txt(text: str, *, bom: bool = True) -> bytes:
    body = text.encode("utf-16-le")
    return (b"\xff\xfe" + body) if bom else body


def make_random_bytes(n: int, seed: int = 99) -> bytes:
    """Deterministic pseudo-random bytes, for magic+garbage fixtures."""
    rng = random.Random(seed)
    return bytes(rng.randbytes(n)) if n > 0 else b""
