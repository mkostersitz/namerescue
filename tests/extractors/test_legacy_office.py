"""Tests for the legacy Office & RTF extractor (WP-02): doc, xls, ppt, rtf.

Fixtures are built in ``_legacy_office_fixtures.py`` (private to this test
module, not shared with ``tests/fixtures/make_fixtures.py``). Every fixture
is generated at runtime, deterministic, and well under 50 KB.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from namerescue.core.plugin import BAND_HIGH, BAND_LOW, BAND_MEDIUM, Evidence
from namerescue.extractors.legacy_office import EXTRACTOR, LegacyOfficeExtractor

from . import _legacy_office_fixtures as fx


def _extract(path: Path) -> Evidence:
    return EXTRACTOR.extract(str(path), path.stat().st_size)


# --------------------------------------------------------------------------
# Contract shape
# --------------------------------------------------------------------------


def test_extractor_declares_expected_types() -> None:
    assert EXTRACTOR.types == {"doc", "xls", "ppt", "rtf"}
    assert isinstance(EXTRACTOR, LegacyOfficeExtractor)


# --------------------------------------------------------------------------
# (a) well-formed -> candidate + band
# --------------------------------------------------------------------------


def test_ole_doc_title_and_created_is_high(tmp_path: Path) -> None:
    """Package acceptance: OLE doc fixture with Title="Quarterly report",
    created 2018-05-01 -> High "2018-05-01 Quarterly report".
    """
    p = fx.make_ole_doc_with_title(
        tmp_path / "report.doc", title="Quarterly report", created=datetime(2018, 5, 1)
    )
    ev = _extract(p)

    assert not ev.damaged
    assert ev.fields.get("title") == "Quarterly report"
    top = max(ev.candidates, key=lambda c: c.confidence)
    assert top.confidence >= BAND_HIGH
    assert top.name == "2018-05-01 Quarterly report"
    assert top.source == "ole-summary-title-created"


def test_rtf_info_title_is_high(tmp_path: Path) -> None:
    """Package acceptance: RTF with {\\info{\\title Meeting notes}} -> High."""
    p = fx.make_rtf_with_title(tmp_path / "notes.rtf", title="Meeting notes")
    ev = _extract(p)

    assert ev.fields.get("title") == "Meeting notes"
    top = max(ev.candidates, key=lambda c: c.confidence)
    assert top.confidence >= BAND_HIGH
    assert top.name == "Meeting notes"
    assert top.source == "rtf-info-title"


def test_rtf_body_only_is_medium_first_line(tmp_path: Path) -> None:
    """Package acceptance: RTF without an info group but with body text ->
    Medium first-line candidate.
    """
    p = fx.make_rtf_body_only(tmp_path / "memo.rtf", first_line="Minutes of the board meeting")
    ev = _extract(p)

    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert BAND_MEDIUM <= cand.confidence < BAND_HIGH
    assert cand.source == "rtf-first-line"
    assert "Minutes of the board meeting" in cand.name


def test_xls_boundsheet_names_is_medium(tmp_path: Path) -> None:
    """Package acceptance: xls fixture with BOUNDSHEET names -> Medium
    candidate containing them.
    """
    p = fx.make_ole_xls_with_sheets(
        tmp_path / "budget.xls", sheet_names=["Sheet1", "Q1 Budget", "Q2 Budget"]
    )
    ev = _extract(p)

    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert BAND_MEDIUM <= cand.confidence < BAND_HIGH
    assert cand.source == "xls-boundsheet"
    assert "Q1 Budget" in cand.name
    assert "Q2 Budget" in cand.name
    # The default "SheetN" placeholder name must be filtered out.
    assert "Sheet1" not in cand.name


def test_ppt_text_atom_is_a_candidate(tmp_path: Path) -> None:
    p = fx.make_ole_ppt_with_text(tmp_path / "deck.ppt", text="Annual strategy review deck")
    ev = _extract(p)

    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert cand.confidence >= BAND_LOW
    assert cand.source == "ppt-text-atom"
    assert "Annual strategy review deck" in cand.name


def test_doc_content_scrape_first_line_is_a_candidate(tmp_path: Path) -> None:
    """No SummaryInformation title -> falls back to the WordDocument content
    scrape (Medium/Low first line).
    """
    p = fx.make_ole_doc_with_title(
        tmp_path / "draft.doc",
        title="",  # empty title must be treated as absent, not a High candidate
        created=datetime(2019, 1, 1),
        body_text="This is the first readable line of the document",
    )
    ev = _extract(p)

    sources = {c.source for c in ev.candidates}
    assert "doc-first-line" in sources
    doc_cand = next(c for c in ev.candidates if c.source == "doc-first-line")
    assert "This is the first readable line" in doc_cand.name


# --------------------------------------------------------------------------
# (e) damaged OLE salvage
# --------------------------------------------------------------------------


def test_corrupt_ole_salvages_title_and_sets_damaged(tmp_path: Path) -> None:
    """Package acceptance: corrupt OLE (FAT sector zeroed) with intact
    SummaryInformation bytes -> salvage yields title, damaged=True.
    """
    p = fx.make_corrupt_ole_summary(
        tmp_path / "recovered.doc", title="Salvaged Title", created=datetime(2020, 3, 4)
    )
    ev = _extract(p)

    assert ev.damaged is True
    assert ev.fields.get("title") == "Salvaged Title"
    assert any("Salvaged Title" in c.name for c in ev.candidates)
    assert any(c.confidence >= BAND_HIGH for c in ev.candidates)


# --------------------------------------------------------------------------
# (b) truncated at 60% -> no crash
# --------------------------------------------------------------------------


def test_ole_doc_truncated_60_percent_no_crash(tmp_path: Path) -> None:
    full = fx.make_ole_doc_with_title(
        tmp_path / "full.doc", title="Quarterly report", created=datetime(2018, 5, 1)
    )
    data = full.read_bytes()
    truncated = tmp_path / "truncated.doc"
    truncated.write_bytes(data[: int(len(data) * 0.6)])

    ev = _extract(truncated)
    assert isinstance(ev, Evidence)


def test_xls_truncated_60_percent_no_crash(tmp_path: Path) -> None:
    full = fx.make_ole_xls_with_sheets(tmp_path / "full.xls", sheet_names=["Q1 Budget", "Q2 Budget"])
    data = full.read_bytes()
    truncated = tmp_path / "truncated.xls"
    truncated.write_bytes(data[: int(len(data) * 0.6)])

    ev = _extract(truncated)
    assert isinstance(ev, Evidence)


def test_rtf_truncated_60_percent_no_crash(tmp_path: Path) -> None:
    full = fx.make_rtf_with_title(tmp_path / "full.rtf", title="Meeting notes")
    data = full.read_bytes()
    truncated = tmp_path / "truncated.rtf"
    truncated.write_bytes(data[: int(len(data) * 0.6)])

    ev = _extract(truncated)
    assert isinstance(ev, Evidence)


# --------------------------------------------------------------------------
# (c) correct magic header followed by random bytes -> no crash
# --------------------------------------------------------------------------


def test_ole_magic_then_random_no_crash(tmp_path: Path) -> None:
    p = fx.make_ole_magic_then_random(tmp_path / "garbage.doc")
    ev = _extract(p)
    assert isinstance(ev, Evidence)


def test_rtf_magic_then_random_no_crash(tmp_path: Path) -> None:
    p = fx.make_rtf_magic_then_random(tmp_path / "garbage.rtf")
    ev = _extract(p)
    assert isinstance(ev, Evidence)


# --------------------------------------------------------------------------
# (d) empty file -> no crash
# --------------------------------------------------------------------------


def test_empty_file_no_crash(tmp_path: Path) -> None:
    p = tmp_path / "empty.doc"
    p.write_bytes(b"")
    ev = EXTRACTOR.extract(str(p), 0)
    assert isinstance(ev, Evidence)
    assert ev.candidates == []
    assert ev.damaged is False


def test_missing_file_no_crash(tmp_path: Path) -> None:
    p = tmp_path / "does_not_exist.doc"
    ev = EXTRACTOR.extract(str(p), 0)
    assert isinstance(ev, Evidence)


# --------------------------------------------------------------------------
# Misc robustness
# --------------------------------------------------------------------------


def test_unrelated_binary_no_crash(tmp_path: Path) -> None:
    p = tmp_path / "notdoc.doc"
    p.write_bytes(bytes(range(256)) * 4)
    ev = _extract(p)
    assert isinstance(ev, Evidence)
    assert ev.candidates == []
