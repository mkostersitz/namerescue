"""Apple/QuickTime metadata recognizers (iPhone MOV / Live Photo videos)."""

from __future__ import annotations

from pathlib import Path

from namerescue.core.plugin import BAND_HIGH
from namerescue.extractors import video
from namerescue.extractors.video import EXTRACTOR

from . import _apple_fixtures as ax


def _extract(path: Path):
    return EXTRACTOR.extract(str(path), path.stat().st_size)


def _best(ev):
    return max(ev.candidates, key=lambda c: c.confidence)


def test_iphone_mov_named_from_local_creation_date_and_model(tmp_path: Path) -> None:
    p = ax.write(tmp_path / "IMG_0001.MOV", ax.build_iphone_mov(ax.APPLE_ITEMS))
    ev = _extract(p)
    best = _best(ev)
    # Local wall-clock time (14:02:11), NOT the UTC mvhd time (21:02:11).
    assert best.name == "2019-03-12 14.02.11 iPhone 12 Pro"
    assert best.source == "mov-apple-creationdate"
    assert best.confidence >= BAND_HIGH
    assert ev.fields["make"] == "Apple"
    assert ev.fields["model"] == "iPhone 12 Pro"
    assert ev.fields["software"] == "14.4"
    assert ev.fields["date"] == "2019-03-12 14:02:11"
    assert ev.fields["location"] == "37.77490,-122.41940"
    assert "live_photo" not in ev.fields
    assert ev.damaged is False


def test_live_photo_marker_and_content_identifier(tmp_path: Path) -> None:
    p = ax.write(tmp_path / "IMG_0002.MOV", ax.build_iphone_mov(ax.LIVE_ITEMS))
    ev = _extract(p)
    assert _best(ev).name == "2019-03-12 14.02.11 iPhone 12 Pro Live Photo"
    assert ev.fields["live_photo"] == "yes"
    assert ev.fields["content_identifier"] == "8F3A2C1E-5B7D-4E9A-9C21-0A1B2C3D4E5F"


def test_iso_fullbox_meta_layout_is_handled(tmp_path: Path) -> None:
    data = ax.build_iphone_mov(ax.APPLE_ITEMS, iso_fullbox=True)
    ev = _extract(ax.write(tmp_path / "x.mov", data))
    assert _best(ev).name == "2019-03-12 14.02.11 iPhone 12 Pro"


def test_make_only_apple_gets_generic_label(tmp_path: Path) -> None:
    items = {
        "com.apple.quicktime.make": "Apple",
        "com.apple.quicktime.creationdate": "2020-01-02T03:04:05+0100",
    }
    ev = _extract(ax.write(tmp_path / "x.mov", ax.build_iphone_mov(items)))
    assert _best(ev).name == "2020-01-02 03.04.05 iPhone video"


def test_without_creationdate_falls_back_to_mvhd(tmp_path: Path) -> None:
    items = {"com.apple.quicktime.model": "iPhone 8"}
    ev = _extract(ax.write(tmp_path / "x.mov", ax.build_iphone_mov(items)))
    best = _best(ev)
    assert best.source == "mp4-creation-time"
    assert ev.fields["model"] == "iPhone 8"


def test_implausible_creationdate_is_ignored(tmp_path: Path) -> None:
    items = {"com.apple.quicktime.creationdate": "1904-01-01T00:00:00+0000"}
    ev = _extract(ax.write(tmp_path / "x.mov", ax.build_iphone_mov(items)))
    assert all(c.source != "mov-apple-creationdate" for c in ev.candidates)


def test_headless_mov_is_recovered_by_moov_signature(tmp_path: Path) -> None:
    p = ax.write(tmp_path / "SHA1NAME.mov", ax.build_headless_mov(ax.LIVE_ITEMS))
    ev = _extract(p)
    assert _best(ev).name == "2019-03-12 14.02.11 iPhone 12 Pro Live Photo"
    assert ev.damaged is True  # head lost; metadata recovered by signature


def test_headless_without_moov_yields_nothing(tmp_path: Path) -> None:
    p = ax.write(tmp_path / "junk.mov", ax.deterministic_random(20000, seed=5))
    ev = _extract(p)
    assert ev.candidates == []


def test_truncated_meta_does_not_raise(tmp_path: Path) -> None:
    data = ax.build_iphone_mov(ax.LIVE_ITEMS)
    for cut in (len(data) - 10, len(data) - 120, len(data) - 300):
        ev = _extract(ax.write(tmp_path / f"t{cut}.mov", data[:cut]))
        assert isinstance(ev.candidates, list)


def test_parse_meta_survives_garbage() -> None:
    assert video._parse_apple_meta(b"") == {}
    assert video._parse_apple_meta(b"\xff" * 64) == {}
    assert video._parse_apple_meta(b"\x00\x00\x00\x00hdlr" + b"\x00" * 10) == {}
