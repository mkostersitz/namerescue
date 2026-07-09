"""Local, code-generated PDF fixtures for the pdf extractor tests only.

Kept separate from ``tests/fixtures/make_fixtures.py`` (shared across work
packages, not touched here) per the WP-03 orchestration note. Every fixture
is built at runtime with ``pypdf``'s writer plus small hand-assembled
content streams; nothing is committed as a binary blob, nothing exceeds
50 KB, and randomness (where used) is seeded so fixtures are byte-for-byte
reproducible across runs and machines.
"""

from __future__ import annotations

import random
from io import BytesIO
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def _write_bytes(writer: PdfWriter) -> bytes:
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def make_pdf_with_metadata(
    path: str | Path,
    *,
    title: str | None = None,
    creation_date: str | None = None,
) -> Path:
    """A minimal well-formed PDF (one blank page) with DocInfo metadata.

    ``creation_date`` is the raw ``D:YYYYMMDDhhmmss`` DocInfo form.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    meta: dict[str, str] = {}
    if title is not None:
        meta["/Title"] = title
    if creation_date is not None:
        meta["/CreationDate"] = creation_date
    if meta:
        w.add_metadata(meta)
    p.write_bytes(_write_bytes(w))
    return p


def make_pdf_with_first_page_text(path: str | Path, lines: list[str]) -> Path:
    """A PDF with no DocInfo title, but a real text content stream on page 1.

    ``lines`` are drawn top-to-bottom with a base-14 Helvetica font (no
    embedding needed) so ``pypdf``'s ``extract_text()`` can recover them.
    Blank entries in ``lines`` are skipped (nothing to draw) but still
    advance the cursor, matching the "blank/short line follows" headline
    shape the extractor looks for.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    w = PdfWriter()
    page = w.add_blank_page(width=612, height=792)

    ops = []
    y = 720
    for line in lines:
        if line:
            escaped = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
            ops.append(f"BT /F1 14 Tf 72 {y} Td ({escaped}) Tj ET")
        y -= 40
    content = "\n".join(ops).encode("latin-1", "replace")

    stream_obj = DecodedStreamObject()
    stream_obj.set_data(content)
    stream_ref = w._add_object(stream_obj)  # noqa: SLF001 - fixture-only low-level access

    font_obj = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    font_ref = w._add_object(font_obj)  # noqa: SLF001

    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
    )
    page[NameObject("/Contents")] = stream_ref

    p.write_bytes(_write_bytes(w))
    return p


def make_truncated_pdf(
    path: str | Path,
    *,
    title: str,
    creation_date: str | None = None,
    keep_fraction: float = 0.6,
) -> Path:
    """Build a well-formed PDF with DocInfo, then truncate to ``keep_fraction``.

    ``pypdf`` writes the xref table and trailer at the very end, so cutting
    the tail (the classic recovered-PDF failure) destroys them while
    leaving the DocInfo object -- near the front -- intact. The Title stays
    readable to a raw byte-scan even though ``pypdf`` can no longer open
    the file at all.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    meta = {"/Title": title}
    if creation_date is not None:
        meta["/CreationDate"] = creation_date
    w.add_metadata(meta)
    data = _write_bytes(w)
    cut = int(len(data) * keep_fraction)
    p.write_bytes(data[:cut])
    return p


def make_encrypted_pdf(
    path: str | Path,
    *,
    title: str,
    creation_date: str | None = None,
    owner_password: str = "ownersecret",
) -> Path:
    """An encrypted PDF (empty user password) with a readable DocInfo title."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    meta = {"/Title": title}
    if creation_date is not None:
        meta["/CreationDate"] = creation_date
    w.add_metadata(meta)
    w.encrypt(user_password="", owner_password=owner_password)
    p.write_bytes(_write_bytes(w))
    return p


def make_pdf_magic_plus_random(path: str | Path, n: int = 4096, seed: int = 4242) -> Path:
    """``%PDF-1.4`` header followed by deterministic random bytes.

    No valid object structure at all: exercises the "pypdf can't open it,
    salvage finds nothing either" path without crashing.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    body = b"%PDF-1.4\n" + rng.randbytes(n)
    p.write_bytes(body)
    return p


def make_empty_pdf(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"")
    return p
