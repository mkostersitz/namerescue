"""Tests for the video extractor (WP-06): mp4, mkv, avi, mov, wmv.

Fixtures are hand-built in ``_video_fixtures.py`` (private to this WP, not
shared with tests/fixtures/make_fixtures.py) from stdlib primitives only --
no real media, nothing committed to the repo (everything is written under
pytest's ``tmp_path``).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from namerescue.core.plugin import BAND_HIGH, BAND_LOW, Evidence
from namerescue.extractors import video
from namerescue.extractors.video import EXTRACTOR

from . import _video_fixtures as fx

_HEAD_TAIL_CAP = 16 * 1024 * 1024  # head 8 MiB + tail 8 MiB, see video.py


class _CountingFile:
    """Wraps a real file object and tracks bytes actually returned by read()."""

    def __init__(self, fh) -> None:
        self._fh = fh
        self.bytes_read = 0

    def read(self, n: int = -1) -> bytes:
        data = self._fh.read(n)
        self.bytes_read += len(data)
        return data

    def seek(self, *args, **kwargs):
        return self._fh.seek(*args, **kwargs)

    def close(self):
        return self._fh.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._fh.close()
        return False

    def __getattr__(self, name):
        return getattr(self._fh, name)


# --------------------------------------------------------------------------
# Contract basics
# --------------------------------------------------------------------------


def test_declares_expected_types() -> None:
    assert EXTRACTOR.types == {"mp4", "mkv", "avi", "mov", "wmv"}


def test_empty_file_no_crash(tmp_path: Path) -> None:
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    ev = EXTRACTOR.extract(str(empty), 0)
    assert isinstance(ev, Evidence)
    assert ev.candidates == []
    assert ev.damaged is False


def test_missing_file_no_crash(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.mp4"
    ev = EXTRACTOR.extract(str(missing), 0)
    assert isinstance(ev, Evidence)
    assert ev.candidates == []


# --------------------------------------------------------------------------
# Well-formed -> High title candidate (per container)
# --------------------------------------------------------------------------


def test_mp4_well_formed_title(tmp_path: Path) -> None:
    from datetime import datetime

    p = fx.make_mp4_with_title(
        tmp_path / "clip.mp4", title="Vacation Clip", creation_dt=datetime(2019, 6, 2, 12, 34, 56)
    )
    size = p.stat().st_size
    ev = EXTRACTOR.extract(str(p), size)

    assert isinstance(ev, Evidence)
    assert ev.damaged is False
    best = max(ev.candidates, key=lambda c: c.confidence)
    assert best.name == "Vacation Clip"
    assert best.confidence >= BAND_HIGH
    assert best.source == "mp4-udta-title"
    assert ev.fields.get("title") == "Vacation Clip"
    assert "date" in ev.fields
    # A Low technical descriptor should also be present.
    assert any(c.confidence < 0.5 for c in ev.candidates)


def test_mp4_creation_time_only_is_high(tmp_path: Path) -> None:
    from datetime import datetime

    dt = datetime(2021, 1, 15, 8, 30, 0)
    data = fx.build_mp4_with_title_bytes(title=None, creation_dt=dt)
    p = tmp_path / "cam.mp4"
    p.write_bytes(data)
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)

    best = max(ev.candidates, key=lambda c: c.confidence)
    assert best.confidence >= BAND_HIGH
    assert best.source == "mp4-creation-time"
    assert "2021-01-15" in best.name


def test_avi_well_formed_info(tmp_path: Path) -> None:
    p = fx.make_avi_with_info(tmp_path / "party.avi", title="Birthday Party")
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)

    assert isinstance(ev, Evidence)
    best = max(ev.candidates, key=lambda c: c.confidence)
    assert best.name == "Birthday Party"
    assert best.confidence >= BAND_HIGH
    assert best.source == "avi-inam"
    assert ev.fields.get("width") == "1920"
    assert ev.fields.get("height") == "1080"


def test_mkv_well_formed_title(tmp_path: Path) -> None:
    p = fx.make_mkv_with_title(tmp_path / "reunion.mkv", title="Family Reunion")
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)

    assert isinstance(ev, Evidence)
    best = max(ev.candidates, key=lambda c: c.confidence)
    assert best.name == "Family Reunion"
    assert best.confidence >= BAND_HIGH
    assert best.source == "mkv-title"
    assert ev.fields.get("muxer") == "libmatroska-0.0"


def test_wmv_well_formed_title(tmp_path: Path) -> None:
    p = fx.make_wmv_with_title(tmp_path / "home.wmv", title="Home Movie")
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)

    assert isinstance(ev, Evidence)
    best = max(ev.candidates, key=lambda c: c.confidence)
    assert best.name == "Home Movie"
    assert best.confidence >= BAND_HIGH
    assert best.source == "asf-title"
    assert "duration_s" in ev.fields


# --------------------------------------------------------------------------
# Damage handling
# --------------------------------------------------------------------------


def test_mp4_moov_lost_is_damaged_low_only(tmp_path: Path) -> None:
    """ftyp + mdat, no moov at all (as if a trailing moov was truncated
    away by the recovery process) -> Low descriptor only, damaged=True,
    no crash."""
    p = fx.make_mp4_no_moov(tmp_path / "truncated.mp4")
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)

    assert isinstance(ev, Evidence)
    assert ev.damaged is True
    assert len(ev.candidates) == 1
    assert ev.candidates[0].name.startswith("video")
    assert BAND_LOW <= ev.candidates[0].confidence < 0.5
    assert "title" not in ev.fields


@pytest.mark.parametrize("builder_name", ["mp4", "avi", "mkv", "wmv"])
def test_truncated_at_60_percent_no_crash(tmp_path: Path, builder_name: str) -> None:
    builders = {
        "mp4": fx.build_mp4_with_title_bytes,
        "avi": fx.build_avi_with_info_bytes,
        "mkv": fx.build_mkv_with_title_bytes,
        "wmv": fx.build_wmv_with_title_bytes,
    }
    data = builders[builder_name]()
    cut = data[: int(len(data) * 0.6)]
    p = tmp_path / f"cut.{builder_name}"
    p.write_bytes(cut)

    ev = EXTRACTOR.extract(str(p), len(cut))
    assert isinstance(ev, Evidence)
    assert isinstance(ev.candidates, list)
    assert isinstance(ev.damaged, bool)


@pytest.mark.parametrize("kind", ["mp4", "avi", "mkv", "wmv"])
def test_magic_header_then_random_no_crash(tmp_path: Path, kind: str) -> None:
    p = fx.make_magic_plus_random(tmp_path / f"garbage.{kind}", kind=kind, n_random=8192, seed=42)
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)
    assert isinstance(ev, Evidence)
    assert isinstance(ev.candidates, list)


# --------------------------------------------------------------------------
# Read cap and head/tail moov placement
# --------------------------------------------------------------------------


def test_read_cap_on_huge_sparse_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    total_size = 100 * 1024 * 1024
    p = fx.make_mp4_huge_sparse(tmp_path / "huge.mp4", total_size=total_size)

    real_open = open
    counters: list[_CountingFile] = []

    def counting_open(path, mode="r", *args, **kwargs):
        fh = real_open(path, mode, *args, **kwargs)
        wrapper = _CountingFile(fh)
        counters.append(wrapper)
        return wrapper

    monkeypatch.setattr(video, "open", counting_open, raising=False)

    ev = EXTRACTOR.extract(str(p), total_size)

    assert isinstance(ev, Evidence)
    total_read = sum(c.bytes_read for c in counters)
    assert total_read <= _HEAD_TAIL_CAP, f"read {total_read} bytes, cap is {_HEAD_TAIL_CAP}"
    assert total_read > 0


def test_mp4_moov_in_tail_window_is_found(tmp_path: Path) -> None:
    """A file bigger than the combined 16 MiB window, with ``moov`` placed
    only in the last 8 MiB -- verifies the head-OR-tail moov scan."""
    total_size = 20 * 1024 * 1024
    p = fx.make_mp4_moov_in_tail(tmp_path / "tail_moov.mp4", total_size=total_size, title="Tail Title")

    ev = EXTRACTOR.extract(str(p), total_size)

    assert isinstance(ev, Evidence)
    best = max(ev.candidates, key=lambda c: c.confidence, default=None)
    assert best is not None
    assert best.name == "Tail Title"
    assert best.confidence >= BAND_HIGH
    assert best.source == "mp4-udta-title"
