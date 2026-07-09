"""Tests for the modern-Office (docx/xlsx/pptx) extractor -- WP-01.

Fixtures are built locally in ``_ooxml_fixtures.py`` (kept separate from the
shared ``tests/fixtures/make_fixtures.py`` to avoid concurrent-edit
conflicts with other extractor work packages).
"""

from __future__ import annotations

from pathlib import Path

from namerescue.core.plugin import BAND_HIGH, BAND_LOW, BAND_MEDIUM, Evidence
from namerescue.extractors.ooxml import EXTRACTOR

from . import _ooxml_fixtures as fx


def _names(ev: Evidence) -> list[str]:
    return [c.name for c in ev.candidates]


# --------------------------------------------------------------------------
# Module shape
# --------------------------------------------------------------------------


def test_extractor_declares_expected_types() -> None:
    assert EXTRACTOR.types == {"docx", "xlsx", "pptx"}


# --------------------------------------------------------------------------
# (a) well-formed files -> expected candidate + band
# --------------------------------------------------------------------------


def test_docx_title_and_created_yields_high_candidate(tmp_path: Path) -> None:
    p = fx.make_docx(
        tmp_path / "a.docx",
        title="Quarterly Budget Review",
        creator="A. Author",
        created="2023-05-14T09:00:00Z",
    )
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)
    assert ev.damaged is False
    assert ev.fields["title"] == "Quarterly Budget Review"
    assert ev.fields["creator"] == "A. Author"
    high = [c for c in ev.candidates if c.confidence >= BAND_HIGH]
    assert high, ev.candidates
    assert high[0].name == "2023-05-14 Quarterly Budget Review"
    assert high[0].source == "ooxml-core-title-date"


def test_docx_title_only_yields_high_candidate(tmp_path: Path) -> None:
    p = fx.make_docx(tmp_path / "b.docx", title="Board Minutes")
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)
    high = [c for c in ev.candidates if c.confidence >= BAND_HIGH]
    assert any(c.name == "Board Minutes" for c in high)


def test_xlsx_core_title_high(tmp_path: Path) -> None:
    p = fx.make_xlsx(tmp_path / "c.xlsx", title="Annual Forecast", created="2022-01-01")
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)
    high = [c for c in ev.candidates if c.confidence >= BAND_HIGH]
    assert any("Annual Forecast" in c.name for c in high)


def test_pptx_core_title_high(tmp_path: Path) -> None:
    p = fx.make_pptx(tmp_path / "d.pptx", title="Board Deck", created="2021-11-02")
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)
    high = [c for c in ev.candidates if c.confidence >= BAND_HIGH]
    assert any("Board Deck" in c.name for c in high)


# --------------------------------------------------------------------------
# Package-specific acceptance criteria
# --------------------------------------------------------------------------


def test_docx_empty_title_with_heading_yields_medium_from_heading(tmp_path: Path) -> None:
    p = fx.make_docx(
        tmp_path / "e.docx",
        title=None,
        heading="Recovery Procedures Overview",
        paragraph="This paragraph should be superseded by the heading text.",
    )
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)
    assert "title" not in ev.fields
    assert ev.fields["first_heading"] == "Recovery Procedures Overview"
    medium = [c for c in ev.candidates if BAND_MEDIUM <= c.confidence < BAND_HIGH]
    assert any(c.name == "Recovery Procedures Overview" for c in medium)
    assert not any(c.confidence >= BAND_HIGH for c in ev.candidates)


def test_docx_no_title_no_heading_falls_back_to_first_paragraph(tmp_path: Path) -> None:
    p = fx.make_docx(
        tmp_path / "f.docx",
        title=None,
        heading=None,
        paragraph="A recovered paragraph with several distinct words present.",
    )
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)
    assert ev.fields["first_paragraph"].startswith("A recovered paragraph")
    medium = [c for c in ev.candidates if BAND_MEDIUM <= c.confidence < BAND_HIGH]
    assert any(c.source == "ooxml-docx-first-paragraph" for c in medium)


def test_xlsx_named_sheets_appear_in_candidate(tmp_path: Path) -> None:
    p = fx.make_xlsx(tmp_path / "g.xlsx", sheet_names=("Budget 2023", "Actuals"))
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)
    assert ev.fields["sheets"] == "Budget 2023, Actuals"
    assert any("Budget 2023" in n and "Actuals" in n for n in _names(ev))


def test_xlsx_default_sheet_names_are_not_candidates(tmp_path: Path) -> None:
    p = fx.make_xlsx(tmp_path / "h.xlsx", sheet_names=("Sheet1", "Sheet2"))
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)
    assert "sheets" not in ev.fields
    assert not any("Sheet1" in n for n in _names(ev))


def test_xlsx_header_row_detected(tmp_path: Path) -> None:
    p = fx.make_xlsx(
        tmp_path / "i.xlsx",
        header=["Region", "Revenue", "Quarter"],
        numeric_row=["12", "100", "1"],
    )
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)
    assert ev.fields["header_row"] == "Region Revenue Quarter"
    assert any(c.source == "ooxml-xlsx-header-row" for c in ev.candidates)


def test_template_default_titles_never_appear_in_candidates(tmp_path: Path) -> None:
    for kind, title, builder in (
        ("docx", "Document1", fx.make_docx),
        ("pptx", "Presentation1", fx.make_pptx),
    ):
        p = builder(tmp_path / f"template_{kind}.{kind}", title=title)
        ev = EXTRACTOR.extract(str(p), p.stat().st_size)
        assert "title" not in ev.fields, (kind, ev.fields)
        assert not any(title in n for n in _names(ev)), (kind, ev.candidates)

    xp = fx.make_xlsx(tmp_path / "template.xlsx", title="Book1")
    ev = EXTRACTOR.extract(str(xp), xp.stat().st_size)
    assert "title" not in ev.fields
    assert not any("Book1" in n for n in _names(ev))


def test_docx_truncated_tail_salvage_recovers_title(tmp_path: Path) -> None:
    full = fx.make_docx(
        tmp_path / "full.docx",
        title="Recovered Contract Draft",
        creator="Legal Team",
        created="2020-03-09T12:00:00Z",
        filler_paragraphs=400,  # inflate the file so the 30% cut lands well
    )                           # inside word/document.xml, not docProps/core.xml
    truncated = fx.truncated_copy(full, tmp_path / "truncated.docx", keep_fraction=0.7)
    size = truncated.stat().st_size
    assert size < full.stat().st_size

    ev = EXTRACTOR.extract(str(truncated), size)
    assert ev.damaged is True
    assert ev.fields.get("title") == "Recovered Contract Draft"
    high = [c for c in ev.candidates if c.confidence >= BAND_HIGH]
    assert any("Recovered Contract Draft" in c.name for c in high)
    assert any(c.source.startswith("ooxml-salvage-core-title") for c in high)


# --------------------------------------------------------------------------
# Mandatory robustness tests (never crash)
# --------------------------------------------------------------------------


def test_truncated_at_60_percent_does_not_crash(tmp_path: Path) -> None:
    full = fx.make_docx(
        tmp_path / "full2.docx",
        title="Some Report",
        heading="Executive Summary",
        filler_paragraphs=300,
    )
    truncated = fx.truncated_copy(full, tmp_path / "truncated60.docx", keep_fraction=0.6)
    size = truncated.stat().st_size

    ev = EXTRACTOR.extract(str(truncated), size)
    assert isinstance(ev, Evidence)
    assert isinstance(ev.fields, dict)
    assert isinstance(ev.candidates, list)
    assert isinstance(ev.damaged, bool)


def test_magic_header_with_random_bytes_does_not_crash(tmp_path: Path) -> None:
    p = fx.make_magic_header_random(tmp_path / "garbage.docx", n=4096, seed=99)
    ev = EXTRACTOR.extract(str(p), p.stat().st_size)
    assert isinstance(ev, Evidence)
    assert isinstance(ev.fields, dict)
    assert isinstance(ev.candidates, list)
    assert isinstance(ev.damaged, bool)


def test_empty_file_does_not_crash(tmp_path: Path) -> None:
    p = fx.make_empty(tmp_path / "empty.xlsx")
    ev = EXTRACTOR.extract(str(p), 0)
    assert isinstance(ev, Evidence)
    assert ev.candidates == []
    assert ev.fields == {}


def test_missing_file_does_not_crash(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.pptx"
    ev = EXTRACTOR.extract(str(missing), 0)
    assert isinstance(ev, Evidence)


def test_low_band_constant_is_lower_than_medium() -> None:
    # Sanity check on the confidence bands used above (not extractor-specific,
    # but documents the ordering this module's candidates rely on).
    assert BAND_LOW < BAND_MEDIUM < BAND_HIGH
