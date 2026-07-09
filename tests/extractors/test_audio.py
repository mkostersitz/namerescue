"""Tests for the audio extractor (WP-04)."""

from __future__ import annotations

from pathlib import Path

from namerescue.core.plugin import BAND_HIGH, BAND_LOW, BAND_MEDIUM, Evidence
from namerescue.extractors.audio import EXTRACTOR

from ._audio_fixtures import (
    make_bare_flac,
    make_bare_mp3,
    make_empty_mp3,
    make_flac_with_tags,
    make_mp3_id3v2_destroyed_v1_present,
    make_mp3_magic_plus_random,
    make_mp3_with_id3v2,
    make_truncated_flac,
    make_truncated_mp3,
    make_wav,
    make_wav_magic_plus_random,
)


def _extract(path: Path) -> Evidence:
    return EXTRACTOR.extract(str(path), path.stat().st_size)


def test_types_declares_expected_audio_types() -> None:
    assert EXTRACTOR.types == {"mp3", "flac", "m4a", "ogg", "wav", "wma"}


# --------------------------------------------------------------------------
# Package acceptance criteria
# --------------------------------------------------------------------------


def test_mp3_full_tags_yield_four_part_high_candidate(tmp_path: Path) -> None:
    p = make_mp3_with_id3v2(
        tmp_path / "song.mp3",
        artist="Pink Floyd",
        album="Wish You Were Here",
        title="Have a Cigar",
        track="3",
    )
    ev = _extract(p)

    assert ev.damaged is False
    assert ev.candidates
    top = ev.candidates[0]
    assert top.name == "Pink Floyd - Wish You Were Here - 03 - Have a Cigar"
    assert top.confidence == 0.95
    assert top.source == "tags-artist-album-track-title"
    assert ev.fields["artist"] == "Pink Floyd"
    assert ev.fields["album"] == "Wish You Were Here"
    assert ev.fields["title"] == "Have a Cigar"
    assert ev.fields["track"] == "3"


def test_mp3_track_with_slash_total_normalizes(tmp_path: Path) -> None:
    p = make_mp3_with_id3v2(
        tmp_path / "song2.mp3",
        artist="Artist",
        album="Album",
        title="Title",
        track="3/12",
    )
    ev = _extract(p)

    assert ev.candidates
    assert ev.candidates[0].name == "Artist - Album - 03 - Title"
    assert ev.fields["track"] == "3"


def test_flac_tags_yield_high_candidate(tmp_path: Path) -> None:
    p = make_flac_with_tags(
        tmp_path / "song.flac",
        artist="Miles Davis",
        album="Kind of Blue",
        title="So What",
        track="1",
    )
    ev = _extract(p)

    assert ev.candidates
    top = ev.candidates[0]
    assert top.name == "Miles Davis - Kind of Blue - 01 - So What"
    assert top.confidence >= BAND_HIGH
    assert ev.damaged is False


def test_mp3_id3v2_destroyed_but_id3v1_present_recovers_high_and_damaged(
    tmp_path: Path,
) -> None:
    p = make_mp3_id3v2_destroyed_v1_present(
        tmp_path / "damaged.mp3",
        artist="Pink Floyd",
        album="Wish You Were Here",
        title="Have a Cigar",
        track="3",
    )
    ev = _extract(p)

    assert ev.damaged is True
    assert ev.candidates
    # ID3v1 fields are capped at 30 chars, so the four-part shape may or may
    # not have every field; a high-band candidate must exist regardless.
    high_candidates = [c for c in ev.candidates if c.confidence >= BAND_HIGH]
    assert high_candidates
    assert "Have a Cigar" in high_candidates[0].name
    assert "Pink Floyd" in high_candidates[0].name


def test_bare_title_track_n_is_filtered_as_junk(tmp_path: Path) -> None:
    p = make_mp3_with_id3v2(tmp_path / "junk.mp3", title="Track 1")
    ev = _extract(p)

    assert not any(c.confidence >= BAND_MEDIUM for c in ev.candidates)


def test_unknown_artist_album_are_filtered_as_junk(tmp_path: Path) -> None:
    p = make_mp3_with_id3v2(
        tmp_path / "unknown.mp3",
        artist="Unknown Artist",
        album="Unknown Album",
        title="Some Real Title",
    )
    ev = _extract(p)

    # Title alone should still surface as a Medium candidate, but no
    # artist-involving shape (artist was junk-filtered to absent).
    assert all("Unknown Artist" not in c.name for c in ev.candidates)
    assert any(c.name == "Some Real Title" for c in ev.candidates)


def test_wav_with_no_tags_yields_low_descriptor_with_duration(tmp_path: Path) -> None:
    p = make_wav(tmp_path / "plain.wav", sample_rate=44100, channels=2, bits=16, n_samples=44100)
    ev = _extract(p)

    assert not any(c.confidence >= BAND_MEDIUM for c in ev.candidates)
    assert ev.candidates
    descriptor = ev.candidates[0]
    assert descriptor.confidence == round(BAND_LOW + 0.05, 3)
    assert descriptor.source == "audio-descriptor"
    assert "audio" in descriptor.name
    assert "m" in descriptor.name and "s" in descriptor.name
    assert "duration_s" in ev.fields


# --------------------------------------------------------------------------
# Mandatory crash-proofing cases (WP shared contract)
# --------------------------------------------------------------------------


def test_truncated_mp3_60_percent_does_not_crash(tmp_path: Path) -> None:
    source = make_mp3_with_id3v2(
        tmp_path / "source.mp3", artist="A", album="B", title="C", track="1", n_frames=60
    )
    p = make_truncated_mp3(tmp_path / "truncated.mp3", source, keep_fraction=0.6)
    ev = _extract(p)

    assert isinstance(ev, Evidence)


def test_truncated_flac_60_percent_does_not_crash(tmp_path: Path) -> None:
    source = make_flac_with_tags(
        tmp_path / "source.flac", artist="A", album="B", title="C", track="1"
    )
    p = make_truncated_flac(tmp_path / "truncated.flac", source, keep_fraction=0.6)
    ev = _extract(p)

    assert isinstance(ev, Evidence)


def test_mp3_magic_header_plus_random_bytes_does_not_crash(tmp_path: Path) -> None:
    p = make_mp3_magic_plus_random(tmp_path / "garbage.mp3")
    ev = _extract(p)

    assert isinstance(ev, Evidence)


def test_wav_magic_header_plus_random_bytes_does_not_crash(tmp_path: Path) -> None:
    p = make_wav_magic_plus_random(tmp_path / "garbage.wav")
    ev = _extract(p)

    assert isinstance(ev, Evidence)


def test_empty_file_does_not_crash(tmp_path: Path) -> None:
    p = make_empty_mp3(tmp_path / "empty.mp3")
    ev = _extract(p)

    assert isinstance(ev, Evidence)
    assert ev.candidates == []
    assert ev.damaged is False


def test_missing_file_does_not_crash(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.mp3"
    ev = EXTRACTOR.extract(str(missing), 0)

    assert isinstance(ev, Evidence)


def test_bare_untagged_mp3_no_crash_and_no_high_candidate(tmp_path: Path) -> None:
    p = make_bare_mp3(tmp_path / "untagged.mp3")
    ev = _extract(p)

    assert isinstance(ev, Evidence)
    assert not any(c.confidence >= BAND_MEDIUM for c in ev.candidates)


def test_bare_untagged_flac_no_crash(tmp_path: Path) -> None:
    p = make_bare_flac(tmp_path / "untagged.flac")
    ev = _extract(p)

    assert isinstance(ev, Evidence)
