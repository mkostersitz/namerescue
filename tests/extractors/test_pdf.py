"""Tests for the PDF extractor (WP-03)."""

from __future__ import annotations

from pathlib import Path

from namerescue.core.plugin import BAND_HIGH, BAND_LOW, BAND_MEDIUM, Evidence
from namerescue.extractors.pdf import EXTRACTOR

from ._pdf_fixtures import (
    make_empty_pdf,
    make_encrypted_pdf,
    make_pdf_magic_plus_random,
    make_pdf_with_first_page_text,
    make_pdf_with_metadata,
    make_truncated_pdf,
)


def _extract(path: Path) -> Evidence:
    return EXTRACTOR.extract(str(path), path.stat().st_size)


def test_types_declares_pdf_only() -> None:
    assert EXTRACTOR.types == {"pdf"}


# --------------------------------------------------------------------------
# Package acceptance criteria
# --------------------------------------------------------------------------


def test_title_and_creation_date_yields_high_candidate_with_formatted_date(
    tmp_path: Path,
) -> None:
    p = make_pdf_with_metadata(
        tmp_path / "doc.pdf",
        title="Quarterly Budget Report",
        creation_date="D:20200115120000",
    )
    ev = _extract(p)

    assert ev.damaged is False
    assert ev.candidates
    top = ev.candidates[0]
    assert top.confidence == BAND_HIGH
    assert top.name == "2020-01-15 Quarterly Budget Report"
    assert top.source == "docinfo-title-date"


def test_msword_wrapped_title_extracts_inner_filename(tmp_path: Path) -> None:
    p = make_pdf_with_metadata(tmp_path / "wrapped.pdf", title="Microsoft Word - Budget_2020.doc")
    ev = _extract(p)

    assert ev.candidates
    top = ev.candidates[0]
    assert top.name == "Budget_2020"
    assert top.confidence == BAND_HIGH
    assert top.source == "docinfo-title-msword-inner"


def test_generic_printer_wrapper_title_extracts_inner_filename(tmp_path: Path) -> None:
    p = make_pdf_with_metadata(tmp_path / "wrapped2.pdf", title="Newsletter.pub")
    ev = _extract(p)

    assert ev.candidates
    top = ev.candidates[0]
    assert top.name == "Newsletter"
    assert top.confidence == BAND_HIGH
    assert top.source == "docinfo-title-wrapper-inner"


def test_no_docinfo_but_headline_first_line_yields_medium_candidate(tmp_path: Path) -> None:
    p = make_pdf_with_first_page_text(
        tmp_path / "headline.pdf",
        ["Quarterly Budget Report", "", "Prepared for the finance committee review."],
    )
    ev = _extract(p)

    assert ev.damaged is False
    assert ev.candidates
    top = ev.candidates[0]
    assert top.confidence == BAND_MEDIUM
    assert top.name == "Quarterly Budget Report"
    assert top.source == "pdf-first-page-headline"


def test_truncated_last_40_percent_salvages_title_from_intact_head(tmp_path: Path) -> None:
    p = make_truncated_pdf(
        tmp_path / "truncated.pdf",
        title="Quarterly Budget Report",
        creation_date="D:20200115120000",
        keep_fraction=0.6,  # last 40% (xref + trailer) gone
    )
    ev = _extract(p)  # must not raise

    assert ev.damaged is True
    assert ev.candidates
    top = ev.candidates[0]
    assert top.confidence == BAND_LOW
    assert "Quarterly Budget Report" in top.name
    assert top.source.startswith("salvage-title")


def test_encrypted_pdf_no_crash_and_docinfo_used_if_readable(tmp_path: Path) -> None:
    p = make_encrypted_pdf(
        tmp_path / "encrypted.pdf",
        title="Encrypted Report",
        creation_date="D:20210102000000",
    )
    ev = _extract(p)  # must not raise

    assert isinstance(ev, Evidence)
    if ev.candidates:  # pypdf could read DocInfo through the empty password
        top = ev.candidates[0]
        assert top.confidence == BAND_HIGH
        assert "Encrypted Report" in top.name


# --------------------------------------------------------------------------
# Mandatory crash-proofing tests (shared contract across all extractor WPs)
# --------------------------------------------------------------------------


def test_junk_title_discarded_no_high_candidate_from_it(tmp_path: Path) -> None:
    p = make_pdf_with_metadata(tmp_path / "untitled.pdf", title="Untitled")
    ev = _extract(p)

    assert isinstance(ev, Evidence)
    for c in ev.candidates:
        assert c.source not in ("docinfo-title", "docinfo-title-date")


def test_magic_header_plus_random_bytes_no_crash(tmp_path: Path) -> None:
    p = make_pdf_magic_plus_random(tmp_path / "garbage.pdf")
    ev = _extract(p)  # must not raise

    assert isinstance(ev, Evidence)
    assert ev.damaged is True
    assert isinstance(ev.candidates, list)


def test_empty_file_no_crash(tmp_path: Path) -> None:
    p = make_empty_pdf(tmp_path / "empty.pdf")
    ev = _extract(p)  # must not raise

    assert isinstance(ev, Evidence)
    assert ev.candidates == []
    assert ev.damaged is False


def test_missing_file_no_crash(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.pdf"
    ev = EXTRACTOR.extract(str(missing), 0)  # must not raise

    assert isinstance(ev, Evidence)
    assert ev.candidates == []
