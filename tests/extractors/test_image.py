"""Tests for the image extractor (WP-05).

Fixtures are generated locally by ``_image_fixtures.py`` (Pillow, code-
generated, deterministic, all well under 50 KB) rather than the shared
``tests/fixtures/make_fixtures.py`` module.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from namerescue.core.plugin import BAND_HIGH, BAND_LOW, BAND_MEDIUM, Evidence
from namerescue.extractors import image as image_mod
from namerescue.extractors.image import EXTRACTOR, ImageExtractor

from . import _image_fixtures as fx


def _extract(path: Path) -> Evidence:
    return EXTRACTOR.extract(str(path), path.stat().st_size if path.exists() else 0)


# --------------------------------------------------------------------------
# Contract basics
# --------------------------------------------------------------------------


def test_declares_expected_types() -> None:
    assert isinstance(EXTRACTOR, ImageExtractor)
    assert EXTRACTOR.types == {"jpg", "png", "gif", "tiff", "heic", "bmp", "webp"}


# --------------------------------------------------------------------------
# Mandatory (a): well-formed file -> expected candidate + band
# --------------------------------------------------------------------------


def test_wellformed_jpeg_exif_datetime_model_is_high(tmp_path: Path) -> None:
    p = fx.make_jpeg_exif_datetime_model(
        tmp_path / "photo.jpg", dt="2021:07:14 18:03:22", model="Canon EOS 80D", make="Canon"
    )
    assert p.stat().st_size < 50 * 1024

    ev = _extract(p)
    assert ev.candidates, "expected at least one candidate"
    top = ev.candidates[0]
    assert top.confidence >= BAND_HIGH
    assert re.match(r"^2021-07-14 18\.03\.22 Canon EOS 80D$", top.name)
    assert ev.fields.get("model") == "Canon EOS 80D"
    assert ev.fields.get("make") == "Canon"
    assert ev.damaged is False


# --------------------------------------------------------------------------
# Mandatory (b): truncated at 60% -> no crash
# --------------------------------------------------------------------------


def test_truncated_60_percent_does_not_crash(tmp_path: Path) -> None:
    src = fx.make_jpeg_exif_datetime_model(tmp_path / "src.jpg")
    trunc = fx.make_truncated(tmp_path / "trunc60.jpg", src, 0.6)

    ev = _extract(trunc)  # must not raise
    assert isinstance(ev, Evidence)


# --------------------------------------------------------------------------
# Mandatory (c): correct magic header + random bytes -> no crash
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "magic",
    [
        b"\xff\xd8\xff\xe0",  # JPEG SOI + APP0 marker start
        b"\x89PNG\r\n\x1a\n",  # PNG signature
        b"GIF89a",  # GIF signature
        b"BM",  # BMP signature
        b"RIFF\x00\x00\x00\x00WEBP",  # WEBP signature (bogus size)
        b"\x00\x00\x00\x18ftypheic",  # HEIC ftyp box start
    ],
    ids=["jpg", "png", "gif", "bmp", "webp", "heic"],
)
def test_magic_plus_random_does_not_crash(tmp_path: Path, magic: bytes) -> None:
    p = fx.make_magic_plus_random(tmp_path / "garbage.bin", magic, total_len=4096, seed=99)
    assert p.stat().st_size < 50 * 1024

    ev = _extract(p)  # must not raise
    assert isinstance(ev, Evidence)


# --------------------------------------------------------------------------
# Mandatory (d): empty file -> no crash
# --------------------------------------------------------------------------


def test_empty_file_does_not_crash(tmp_path: Path) -> None:
    p = fx.make_empty(tmp_path / "empty.jpg")
    ev = _extract(p)
    assert isinstance(ev, Evidence)
    assert ev.candidates == []
    assert ev.damaged is False


def test_missing_file_does_not_crash(tmp_path: Path) -> None:
    ev = EXTRACTOR.extract(str(tmp_path / "does_not_exist.jpg"), 0)
    assert isinstance(ev, Evidence)
    assert ev.candidates == []


# --------------------------------------------------------------------------
# Package-specific acceptance criteria
# --------------------------------------------------------------------------


def test_png_text_title_is_medium(tmp_path: Path) -> None:
    p = fx.make_png_with_title(tmp_path / "album.png", title="Family Reunion Summer")
    assert p.stat().st_size < 50 * 1024

    ev = _extract(p)
    assert ev.candidates
    top = ev.candidates[0]
    assert BAND_MEDIUM <= top.confidence < BAND_HIGH
    assert top.name == "Family Reunion Summer"


def test_jpeg_truncated_to_30_percent_still_yields_high_datetime(tmp_path: Path) -> None:
    src = fx.make_jpeg_exif_datetime_model(
        tmp_path / "src2.jpg", dt="2019:12:25 08:00:00", model="Nikon D850", make="Nikon"
    )
    trunc = fx.make_truncated(tmp_path / "trunc30.jpg", src, 0.3)

    ev = _extract(trunc)  # must not raise regardless of outcome
    assert isinstance(ev, Evidence)
    # EXIF sits in the head; the acceptance criterion expects it to survive
    # a cut to 30% (damaged=True or clean, either is acceptable).
    assert ev.candidates, "expected the datetime to survive a 30% truncation"
    top = ev.candidates[0]
    assert top.confidence >= BAND_HIGH
    assert "2019-12-25 08.00.00" in top.name
    assert isinstance(ev.damaged, bool)


def test_xmp_preserved_filename_is_dot_97_and_matches_stem(tmp_path: Path) -> None:
    p = fx.make_jpeg_exif_xmp_preserved(tmp_path / "recovered.jpg", preserved_name="IMG_4821")
    assert p.stat().st_size < 50 * 1024

    ev = _extract(p)
    assert ev.candidates
    top = ev.candidates[0]
    assert top.confidence == pytest.approx(0.97)
    assert top.name == "IMG_4821"
    assert ev.fields.get("preserved_filename") == "IMG_4821"


def test_bmp_no_metadata_is_low_dimensions_only(tmp_path: Path) -> None:
    p = fx.make_bmp_plain(tmp_path / "plain.bmp", size=(16, 12))
    assert p.stat().st_size < 50 * 1024

    ev = _extract(p)
    assert len(ev.candidates) == 1
    top = ev.candidates[0]
    assert BAND_LOW <= top.confidence < BAND_MEDIUM
    assert top.name == "photo 16x12"


def test_gif_no_metadata_is_low_dimensions_only(tmp_path: Path) -> None:
    p = fx.make_gif_plain(tmp_path / "plain.gif", size=(16, 12))
    ev = _extract(p)
    assert len(ev.candidates) == 1
    assert ev.candidates[0].name == "photo 16x12"
    assert BAND_LOW <= ev.candidates[0].confidence < BAND_MEDIUM


# --------------------------------------------------------------------------
# Zeroed EXIF datetime must be rejected, not surfaced as a candidate.
# --------------------------------------------------------------------------


def test_zeroed_exif_datetime_is_rejected(tmp_path: Path) -> None:
    p = fx.make_jpeg_exif_datetime_model(
        tmp_path / "zeroed.jpg", dt="0000:00:00 00:00:00", model="", make=""
    )
    ev = _extract(p)
    # No datetime-derived candidate should appear; only the dimensions
    # descriptor (if anything) is left.
    for cand in ev.candidates:
        assert "1970" not in cand.name
        assert not re.match(r"^0000-", cand.name)
    assert image_mod._parse_exif_datetime("0000:00:00 00:00:00") is None


# --------------------------------------------------------------------------
# HEIC: real round trip via pillow_heif when available.
# --------------------------------------------------------------------------


def test_heic_round_trip_if_pillow_heif_available(tmp_path: Path) -> None:
    try:
        import pillow_heif  # noqa: F401
    except Exception:
        pytest.skip("pillow_heif not importable in this environment")

    from PIL import Image

    img = Image.new("RGB", (64, 48), color=(80, 90, 100))
    exif = Image.Exif()
    exif[0x0110] = "iPhone 13"
    exif[0x8769] = {0x9003: "2022:03:05 09:15:00"}
    p = tmp_path / "photo.heic"
    img.save(p, format="HEIF", quality=60, exif=exif)
    assert p.stat().st_size < 50 * 1024

    ev = _extract(p)
    assert ev.candidates
    top = ev.candidates[0]
    assert top.confidence >= BAND_HIGH
    assert "2022-03-05 09.15.00" in top.name
    assert "iPhone 13" in top.name


# --------------------------------------------------------------------------
# Manual HEIC salvage fallback (exercised directly: in this environment
# pillow_heif is installed, so Image.open never fails on well-formed HEIC
# and the fallback path is not reachable through EXTRACTOR.extract()).
# --------------------------------------------------------------------------


def test_manual_heic_salvage_reads_embedded_tiff_exif() -> None:
    import struct

    def build_tiff(dt: bytes, model: bytes) -> bytes:
        ifd0_offset = 8
        ifd0_count = 2
        ifd0_size = 2 + ifd0_count * 12 + 4
        exif_ifd_offset = ifd0_offset + ifd0_size
        exif_count = 1
        exif_ifd_size = 2 + exif_count * 12 + 4
        data_offset = exif_ifd_offset + exif_ifd_size

        buf = bytearray()
        buf += b"II" + struct.pack("<H", 42) + struct.pack("<I", ifd0_offset)

        pool = bytearray()
        model_off = data_offset
        pool += model
        buf += struct.pack("<H", ifd0_count)
        buf += struct.pack("<HHI", 0x0110, 2, len(model)) + struct.pack("<I", model_off)
        buf += struct.pack("<HHI", 0x8769, 4, 1) + struct.pack("<I", exif_ifd_offset)
        buf += struct.pack("<I", 0)

        dt_off = data_offset + len(pool)
        pool += dt
        buf += struct.pack("<H", exif_count)
        buf += struct.pack("<HHI", 0x9003, 2, len(dt)) + struct.pack("<I", dt_off)
        buf += struct.pack("<I", 0)

        buf += pool
        return bytes(buf)

    tiff = build_tiff(b"2022:03:05 09:15:00\x00", b"iPhone 13\x00")
    ftyp_box = struct.pack(">I", 24) + b"ftypheic\x00\x00\x00\x00heicmif1"
    data = ftyp_box + tiff + b"\x00" * 100
    assert len(data) < 50 * 1024

    ev = Evidence()
    image_mod._manual_heic_salvage(data, ev)  # exercising the private fallback directly

    assert ev.damaged is True
    assert ev.candidates
    assert "2022-03-05 09.15.00 iPhone 13" == ev.candidates[0].name
