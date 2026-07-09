"""Local, code-generated image fixtures for the image extractor tests only.

Built with Pillow at test time -- nothing is committed as a binary blob,
nothing exceeds 50 KB, nothing is copyrighted media. Deterministic given
fixed inputs (no randomness beyond a seeded PRNG for the "magic + garbage"
fixture) so runs are reproducible. Kept local to this WP (not added to the
shared ``tests/fixtures/make_fixtures.py``) and leading-underscore named so
pytest does not collect it as a test module itself.
"""

from __future__ import annotations

import io
import random
from pathlib import Path

from PIL import Image, PngImagePlugin

_XMP_PRESERVED_TEMPLATE = (
    '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    '<rdf:Description rdf:about="" '
    'xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/">'
    "<photoshop:PreservedFileName>{name}</photoshop:PreservedFileName>"
    "</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end=\"w\"?>"
)


def _write(path: str | Path, data: bytes) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def make_jpeg_exif_datetime_model(
    path: str | Path,
    dt: str = "2021:07:14 18:03:22",
    model: str = "Canon EOS 80D",
    make: str = "Canon",
    size: tuple[int, int] = (64, 48),
) -> Path:
    """JPEG with DateTimeOriginal (Exif sub-IFD) + Make/Model (0th IFD)."""
    img = Image.new("RGB", size, color=(80, 90, 100))
    exif = Image.Exif()
    if make:
        exif[0x010F] = make
    if model:
        exif[0x0110] = model
    if dt:
        exif[0x8769] = {0x9003: dt}
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=60, exif=exif)
    return _write(path, buf.getvalue())


def make_jpeg_exif_xmp_preserved(
    path: str | Path,
    preserved_name: str = "IMG_4821",
    size: tuple[int, int] = (64, 48),
) -> Path:
    """JPEG whose XMP packet carries a PreservedFileName tag."""
    img = Image.new("RGB", size, color=(10, 20, 30))
    xmp = _XMP_PRESERVED_TEMPLATE.format(name=preserved_name).encode("utf-8")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", xmp=xmp)
    return _write(path, buf.getvalue())


def make_png_with_title(
    path: str | Path,
    title: str = "Family Reunion Summer",
    size: tuple[int, int] = (48, 32),
) -> Path:
    """PNG with a tEXt ``Title`` chunk."""
    img = Image.new("RGB", size, color=(20, 30, 40))
    meta = PngImagePlugin.PngInfo()
    meta.add_text("Title", title)
    buf = io.BytesIO()
    img.save(buf, format="PNG", pnginfo=meta)
    return _write(path, buf.getvalue())


def make_bmp_plain(path: str | Path, size: tuple[int, int] = (16, 12)) -> Path:
    """Bare BMP with no metadata at all."""
    img = Image.new("RGB", size, color=(200, 100, 50))
    buf = io.BytesIO()
    img.save(buf, format="BMP")
    return _write(path, buf.getvalue())


def make_gif_plain(path: str | Path, size: tuple[int, int] = (16, 12)) -> Path:
    """Bare GIF with no metadata."""
    img = Image.new("RGB", size, color=(30, 200, 90))
    buf = io.BytesIO()
    img.save(buf, format="GIF")
    return _write(path, buf.getvalue())


def make_truncated(path: str | Path, source: str | Path, fraction: float) -> Path:
    """Write the first ``fraction`` of ``source``'s bytes to ``path``."""
    data = Path(source).read_bytes()
    cut = max(1, int(len(data) * fraction))
    return _write(path, data[:cut])


def make_magic_plus_random(
    path: str | Path, magic: bytes, total_len: int = 4096, seed: int = 99
) -> Path:
    """``magic`` header bytes followed by deterministic pseudo-random tail."""
    rng = random.Random(seed)
    tail = bytes(rng.randbytes(max(0, total_len - len(magic))))
    return _write(path, magic + tail)


def make_empty(path: str | Path) -> Path:
    return _write(path, b"")
