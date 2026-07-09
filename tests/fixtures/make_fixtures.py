"""Code-generated test fixtures for NameRescue.

Every fixture is built at runtime from stdlib primitives — nothing is
committed as a binary blob, nothing exceeds 50 KB, nothing is copyrighted
media. Where randomness is needed it is seeded so fixtures are byte-for-byte
reproducible across runs and machines.

These builders intentionally avoid importing anything from ``namerescue`` —
they are independent ground truth, not derived from the code under test.
"""

from __future__ import annotations

import random
import zipfile
from pathlib import Path

# --------------------------------------------------------------------------
# Plain text
# --------------------------------------------------------------------------


def make_txt(text: str) -> bytes:
    """Return plain-text file bytes (UTF-8)."""
    return text.encode("utf-8")


# --------------------------------------------------------------------------
# OOXML (docx-shaped zip) / plain zip
# --------------------------------------------------------------------------

_CONTENT_TYPES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument'
    '.wordprocessingml.document.main+xml"/>'
    "</Types>"
)

_RELS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/>'
    "</Relationships>"
)


def _document_xml(body: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{body}</w:t></w:r></w:p></w:body>"
        "</w:document>"
    )


def _core_xml(title: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<cp:coreProperties '
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title>"
        "</cp:coreProperties>"
    )


def make_fake_docx(
    path: str | Path,
    title: str | None = None,
    body: str = "Hello recovered world.",
) -> Path:
    """Write a real ZIP shaped like a minimal .docx to ``path``.

    Contains ``[Content_Types].xml`` and ``word/document.xml`` (enough for
    identify's structure probe to say "docx"); adds ``docProps/core.xml``
    with a ``dc:title`` when ``title`` is given (enough for a future
    OOXML extractor to find a title — WP-00's identify test does not need
    this, but propose/smoke tests exercising "no extractor yet" rely on its
    *absence* by default).
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", _RELS_XML)
        zf.writestr("word/document.xml", _document_xml(body))
        if title is not None:
            zf.writestr("docProps/core.xml", _core_xml(title))
    return p


def make_plain_zip(path: str | Path) -> Path:
    """Write an ordinary ZIP (no OOXML parts) to ``path``."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("readme.txt", "just an ordinary archive\n")
        zf.writestr("data/values.csv", "a,b,c\n1,2,3\n")
    return p


# --------------------------------------------------------------------------
# Legacy OLE compound file (doc-shaped)
# --------------------------------------------------------------------------

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def make_fake_ole_doc(path: str | Path) -> Path:
    """Write bytes beginning with the OLE magic, with the UTF-16LE
    ``"WordDocument"`` stream-name signature somewhere in the first 64 KB.

    This is what ``identify._probe_ole`` scans for; it is not a valid OLE
    container (no real directory/FAT sectors), just the byte signature the
    probe needs — matching the WP-00 brief exactly.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    buf = bytearray(_OLE_MAGIC)
    buf.extend(b"\x00" * (512 - len(buf)))  # pad to a sector boundary
    buf.extend("WordDocument".encode("utf-16-le"))
    buf.extend(b"\x00" * 256)  # trailing filler, still well under 64 KB
    p.write_bytes(bytes(buf))
    return p


# --------------------------------------------------------------------------
# PDF with leading garbage (recovery tools often prepend junk)
# --------------------------------------------------------------------------


def make_pdf_with_garbage(path: str | Path, lead: int = 512) -> Path:
    """Write ``lead`` filler bytes, then a minimal ``%PDF-1.4`` body."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    pattern = b"GARBAGE-"
    filler = (pattern * (lead // len(pattern) + 1))[:lead]
    body = (
        b"%PDF-1.4\n"
        b"1 0 obj<< /Type /Catalog >>\nendobj\n"
        b"trailer<< /Root 1 0 R >>\n"
        b"%%EOF\n"
    )
    p.write_bytes(filler + body)
    return p


# --------------------------------------------------------------------------
# MP3 with a minimal ID3v2 header
# --------------------------------------------------------------------------


def make_mp3_with_id3(path: str | Path) -> Path:
    """Write bytes starting with ``ID3`` + a minimal ID3v2.3 header."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    header = b"ID3" + bytes([0x03, 0x00]) + bytes([0x00]) + bytes([0x00, 0x00, 0x00, 0x00])
    # A plausible-looking (not decodable) MPEG frame-sync tail so the file
    # isn't suspiciously empty after the header.
    frame = bytes([0xFF, 0xFB, 0x90, 0x00]) + b"\x00" * 32
    p.write_bytes(header + frame)
    return p


# --------------------------------------------------------------------------
# Deterministic pseudo-random bytes (no type signature -> "unknown")
# --------------------------------------------------------------------------


def make_random_bytes(path: str | Path, n: int, seed: int = 1234) -> Path:
    """Write ``n`` deterministic pseudo-random bytes to ``path``.

    Seeded from a fixed value so the fixture is reproducible. A NUL byte is
    forced into the first few bytes: identify's text-family sniff treats any
    NUL in its sample window as decisive binary evidence, so this guarantees
    the file is never accidentally misclassified as text regardless of what
    the rest of the random stream happens to look like.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    data = bytearray(rng.randbytes(n)) if n > 0 else bytearray()
    if n > 0:
        data[min(16, n - 1)] = 0x00
    p.write_bytes(bytes(data))
    return p


# --------------------------------------------------------------------------
# Mixed tree for E2E / smoke tests
# --------------------------------------------------------------------------


def build_mixed_tree(dest: str | Path, seed: int = 0) -> list[tuple[Path, str]]:
    """Write a small tree of misnamed/mis-extensioned files under ``dest``.

    Returns a list of ``(path, expected_type)`` ground-truth tuples (one
    entry per file written). Includes one exact-duplicate pair (identical
    content, different names) so callers can exercise duplicate detection.
    """
    d = Path(dest)
    d.mkdir(parents=True, exist_ok=True)
    truth: list[tuple[Path, str]] = []

    dup_content = make_txt(
        "Board meeting minutes for the quarterly review session.\n"
        "Attendees discussed budget and roadmap items.\n"
    )

    def txt(name: str, text: str) -> Path:
        p = d / name
        p.write_bytes(make_txt(text))
        return p

    # 1: plain text, wrong extension.
    p = txt("FILE0001.CHK", "The quick brown fox jumps over the lazy dog.\n")
    truth.append((p, "txt"))

    # 2: plain text, no extension at all.
    p = txt("recovered_0002", "A short recovered note with several words.\n")
    truth.append((p, "txt"))

    # 3: fake docx (no title -> no extractor evidence, floor-name candidate).
    p = make_fake_docx(d / "f81A3C.bin", title=None, body="Untitled recovered document.")
    truth.append((p, "docx"))

    # 4: fake docx with a title.
    p = make_fake_docx(d / "FILE0004.DAT", title="Board minutes", body="Meeting notes follow.")
    truth.append((p, "docx"))

    # 5: plain zip (ordinary archive, not OOXML).
    p = make_plain_zip(d / "recovered_0005.tmp")
    truth.append((p, "zip"))

    # 6: fake OLE doc.
    p = make_fake_ole_doc(d / "FILE0006.CHK")
    truth.append((p, "doc"))

    # 7: PDF with 512 bytes of leading garbage.
    p = make_pdf_with_garbage(d / "f9B2E1.dat", lead=512)
    truth.append((p, "pdf"))

    # 8: MP3 with ID3v2 header, no extension.
    p = make_mp3_with_id3(d / "recovered_0008")
    truth.append((p, "mp3"))

    # 9: pure random bytes -> unknown.
    p = make_random_bytes(d / "FILE0009.CHK", 2048, seed=seed + 1)
    truth.append((p, "unknown"))

    # 10: exact duplicate of file #1's sibling content (same bytes, new name).
    p = d / "FILE0010.CHK"
    p.write_bytes(dup_content)
    truth.append((p, "txt"))
    p2 = d / "recovered_0011.tmp"
    p2.write_bytes(dup_content)  # duplicate pair: identical content, different name
    truth.append((p2, "txt"))

    # 12: another PDF (distinct content/lead) for a bit more volume.
    p = make_pdf_with_garbage(d / "f5A1B2.bin", lead=256)
    truth.append((p, "pdf"))

    return truth
