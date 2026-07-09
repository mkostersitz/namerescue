"""Tests for the archive extractor (WP-09): zip, 7z, rar -- list-only."""

from __future__ import annotations

from pathlib import Path

from namerescue.core.plugin import BAND_HIGH, BAND_LOW, BAND_MEDIUM, Evidence
from namerescue.extractors.archive import EXTRACTOR

from ._archive_fixtures import (
    make_7z_flat_members,
    make_7z_magic_plus_random,
    make_7z_single_root,
    make_7z_truncated,
    make_empty_file,
    make_rar4_magic_plus_random,
    make_rar4_truncated,
    make_rar4_wellformed,
    make_rar5_magic_plus_random,
    make_rar5_wellformed,
    make_zip_flat_truncated,
    make_zip_magic_plus_random,
    make_zip_nested,
    make_zip_single_root,
    make_zip_with_comment,
)


def _extract(path: Path) -> Evidence:
    return EXTRACTOR.extract(str(path), path.stat().st_size)


def test_types_declares_zip_7z_rar_only() -> None:
    assert EXTRACTOR.types == {"zip", "7z", "rar"}


# --------------------------------------------------------------------------
# Package acceptance criteria
# --------------------------------------------------------------------------


def test_zip_single_root_dir_yields_high_candidate(tmp_path: Path) -> None:
    p = make_zip_single_root(tmp_path / "archive.zip")
    ev = _extract(p)

    assert ev.damaged is False
    assert ev.candidates
    top = ev.candidates[0]
    assert top.confidence == BAND_HIGH
    assert top.name == "photos-2019"
    assert top.source == "zip-root-dir"
    assert ev.fields["root_dirs"] == "photos-2019"


def test_zip_comment_yields_high_candidate(tmp_path: Path) -> None:
    p = make_zip_with_comment(tmp_path / "commented.zip")
    ev = _extract(p)

    assert ev.damaged is False
    assert ev.candidates
    top = ev.candidates[0]
    assert top.confidence == BAND_HIGH
    assert top.name == "Family vacation photos summer"
    assert top.source == "zip-comment"


def test_zip_truncated_central_directory_salvages_medium_partial_listing(
    tmp_path: Path,
) -> None:
    p = make_zip_flat_truncated(tmp_path / "truncated.zip", keep_fraction=0.6)
    ev = _extract(p)  # must not raise

    assert ev.damaged is True
    assert ev.candidates
    top = ev.candidates[0]
    assert top.confidence == BAND_MEDIUM
    assert top.source == "zip-salvage-members"
    # At least two of the three flat members survived truncation and were
    # recovered from intact local file headers.
    assert int(ev.fields["member_count"]) >= 2


def test_7z_flat_members_yields_member_based_candidate(tmp_path: Path) -> None:
    p = make_7z_flat_members(tmp_path / "flat.7z")
    ev = _extract(p)

    assert ev.damaged is False
    assert ev.candidates
    top = ev.candidates[0]
    assert top.confidence == BAND_MEDIUM
    assert top.source == "7z-members"
    assert "bigfile" in top.name  # largest member ranked first


def test_7z_single_root_dir_yields_high_candidate(tmp_path: Path) -> None:
    p = make_7z_single_root(tmp_path / "rooted.7z")
    ev = _extract(p)

    assert ev.candidates
    top = ev.candidates[0]
    assert top.confidence == BAND_HIGH
    assert top.name == "proj-1.0"
    assert top.source == "7z-root-dir"


def test_rar4_wellformed_lists_names_without_unrar(tmp_path: Path) -> None:
    p = make_rar4_wellformed(tmp_path / "hand_built.rar")
    ev = _extract(p)

    assert ev.damaged is False
    assert ev.candidates
    assert "readme.txt (37); data/values.csv (12)" in ev.fields["top_members"] or (
        "readme.txt" in ev.fields["top_members"] and "data/values.csv" in ev.fields["top_members"]
    )
    assert ev.fields["member_count"] == "2"


def test_rar5_wellformed_lists_names(tmp_path: Path) -> None:
    p = make_rar5_wellformed(tmp_path / "hand_built5.rar")
    ev = _extract(p)

    assert ev.damaged is False
    assert ev.fields["member_count"] == "2"
    assert "readme.txt" in ev.fields["top_members"]


def test_nested_zip_in_zip_lists_outer_only_no_recursion(tmp_path: Path) -> None:
    p = make_zip_nested(tmp_path / "nested.zip")
    ev = _extract(p)

    assert ev.damaged is False
    # The outer archive's own two members are listed...
    assert "bundle/inner.zip" in ev.fields["top_members"]
    assert "bundle/readme.txt" in ev.fields["top_members"]
    # ...and the inner archive's content never appears anywhere in the
    # evidence -- proof extract() never opened/recursed into it.
    all_text = " ".join(ev.fields.values()) + " ".join(c.name for c in ev.candidates)
    assert "secret-inner-file" not in all_text


# --------------------------------------------------------------------------
# Mandatory crash-proofing tests (shared contract across all extractor WPs)
# --------------------------------------------------------------------------


def test_zip_truncated_60_percent_no_crash(tmp_path: Path) -> None:
    p = make_zip_flat_truncated(tmp_path / "trunc60.zip", keep_fraction=0.6)
    ev = _extract(p)  # must not raise
    assert isinstance(ev, Evidence)


def test_7z_truncated_60_percent_no_crash(tmp_path: Path) -> None:
    p = make_7z_truncated(tmp_path / "trunc60.7z", keep_fraction=0.6)
    ev = _extract(p)  # must not raise

    assert isinstance(ev, Evidence)
    assert ev.damaged is True  # py7zr cannot parse a tail-truncated 7z


def test_rar4_truncated_60_percent_no_crash(tmp_path: Path) -> None:
    p = make_rar4_truncated(tmp_path / "trunc60.rar", keep_fraction=0.6)
    ev = _extract(p)  # must not raise

    assert isinstance(ev, Evidence)
    assert ev.damaged is True


def test_zip_magic_plus_random_bytes_no_crash(tmp_path: Path) -> None:
    p = make_zip_magic_plus_random(tmp_path / "garbage.zip")
    ev = _extract(p)  # must not raise

    assert isinstance(ev, Evidence)
    assert isinstance(ev.candidates, list)


def test_7z_magic_plus_random_bytes_no_crash(tmp_path: Path) -> None:
    p = make_7z_magic_plus_random(tmp_path / "garbage.7z")
    ev = _extract(p)  # must not raise

    assert isinstance(ev, Evidence)
    assert isinstance(ev.candidates, list)


def test_rar4_magic_plus_random_bytes_no_crash(tmp_path: Path) -> None:
    p = make_rar4_magic_plus_random(tmp_path / "garbage.rar")
    ev = _extract(p)  # must not raise

    assert isinstance(ev, Evidence)
    assert isinstance(ev.candidates, list)


def test_rar5_magic_plus_random_bytes_no_crash(tmp_path: Path) -> None:
    p = make_rar5_magic_plus_random(tmp_path / "garbage5.rar")
    ev = _extract(p)  # must not raise

    assert isinstance(ev, Evidence)
    assert isinstance(ev.candidates, list)


def test_empty_file_no_crash(tmp_path: Path) -> None:
    p = make_empty_file(tmp_path / "empty.zip")
    ev = _extract(p)  # must not raise

    assert isinstance(ev, Evidence)
    assert ev.candidates == []
    assert ev.damaged is False


def test_missing_file_no_crash(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.zip"
    ev = EXTRACTOR.extract(str(missing), 0)  # must not raise

    assert isinstance(ev, Evidence)
    assert ev.candidates == []


def test_low_band_descriptor_always_present_as_fallback(tmp_path: Path) -> None:
    p = make_zip_single_root(tmp_path / "archive.zip")
    ev = _extract(p)

    assert any(c.source == "zip-descriptor" and c.confidence == BAND_LOW for c in ev.candidates)
