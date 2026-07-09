"""Tests for the WP-08 text-family extractor (txt/csv/html/md/json/xml).

Fixtures are local to this module (``tests/extractors/_text_fixtures.py``),
generated at runtime, deterministic, and well under 50 KB -- the shared
``tests/fixtures/make_fixtures.py`` is left untouched.

Compat note: WP-00's ``tests/core`` and ``tests/e2e`` suites exercise the
original minimal ``txt``-only reference extractor indirectly (through the
pipeline, not a dedicated test file). This replacement keeps the "first line
with >= 3 words" case emitting a candidate with ``source == "txt-first-line"``
at the Low band (~0.35) so those suites stay green; see
``test_txt_first_line_matches_wp00_compat_shape`` below.
"""

from __future__ import annotations

from pathlib import Path

from namerescue.core.plugin import BAND_HIGH, BAND_LOW, BAND_MEDIUM, Evidence
from namerescue.extractors.text import EXTRACTOR

from . import _text_fixtures as fx


def _extract(tmp_path: Path, name: str, data: bytes) -> Evidence:
    p = tmp_path / name
    p.write_bytes(data)
    return EXTRACTOR.extract(str(p), len(data))


# --------------------------------------------------------------------------
# Contract shape
# --------------------------------------------------------------------------


def test_declares_all_six_types() -> None:
    assert EXTRACTOR.types == {"txt", "csv", "html", "md", "json", "xml"}


# --------------------------------------------------------------------------
# Mandatory: empty file -> no crash, empty evidence
# --------------------------------------------------------------------------


def test_empty_file_no_crash(tmp_path: Path) -> None:
    ev = _extract(tmp_path, "empty.txt", b"")
    assert isinstance(ev, Evidence)
    assert ev.candidates == []
    assert ev.fields == {}
    assert ev.damaged is False


def test_missing_file_no_crash(tmp_path: Path) -> None:
    ev = EXTRACTOR.extract(str(tmp_path / "does_not_exist.txt"), 0)
    assert isinstance(ev, Evidence)
    assert ev.candidates == []


# --------------------------------------------------------------------------
# Mandatory: file truncated at 60% -> no crash
# --------------------------------------------------------------------------


def test_truncated_60_percent_html_no_crash(tmp_path: Path) -> None:
    full = fx.make_html(title="Annual Report 2020", body="x" * 2000)
    truncated = full[: int(len(full) * 0.6)]
    ev = _extract(tmp_path, "trunc.html", truncated)
    assert isinstance(ev, Evidence)  # must not raise; candidate list may be empty


def test_truncated_60_percent_json_no_crash(tmp_path: Path) -> None:
    full = fx.make_json_object({"title": "Big Doc", "items": list(range(200))})
    truncated = full[: int(len(full) * 0.6)]
    ev = _extract(tmp_path, "trunc.json", truncated)
    assert isinstance(ev, Evidence)


def test_truncated_60_percent_csv_no_crash(tmp_path: Path) -> None:
    rows = [[f"name{i}", str(i), "2020-01-01"] for i in range(200)]
    full = fx.make_csv(["Name", "Amount", "Date"], rows)
    truncated = full[: int(len(full) * 0.6)]
    ev = _extract(tmp_path, "trunc.csv", truncated)
    assert isinstance(ev, Evidence)


def test_truncated_60_percent_xml_no_crash(tmp_path: Path) -> None:
    full = fx.make_xml("catalog", title="Widgets", extra="<item/>" * 500)
    truncated = full[: int(len(full) * 0.6)]
    ev = _extract(tmp_path, "trunc.xml", truncated)
    assert isinstance(ev, Evidence)


# --------------------------------------------------------------------------
# Mandatory: correct "magic" prefix followed by random bytes -> no crash
# --------------------------------------------------------------------------


def test_json_magic_then_random_no_crash(tmp_path: Path) -> None:
    data = b"{" + fx.make_random_bytes(500, seed=1)
    ev = _extract(tmp_path, "garbage.json", data)
    assert isinstance(ev, Evidence)


def test_html_magic_then_random_no_crash(tmp_path: Path) -> None:
    data = b"<html><head><title>" + fx.make_random_bytes(500, seed=2)
    ev = _extract(tmp_path, "garbage.html", data)
    assert isinstance(ev, Evidence)


def test_xml_magic_then_random_no_crash(tmp_path: Path) -> None:
    data = b"<?xml version='1.0'?><root>" + fx.make_random_bytes(500, seed=3)
    ev = _extract(tmp_path, "garbage.xml", data)
    assert isinstance(ev, Evidence)


def test_md_front_matter_magic_then_random_no_crash(tmp_path: Path) -> None:
    data = b"---\ntitle: " + fx.make_random_bytes(500, seed=4)
    ev = _extract(tmp_path, "garbage.md", data)
    assert isinstance(ev, Evidence)


def test_csv_magic_then_random_no_crash(tmp_path: Path) -> None:
    data = b"Name,Amount,Date\n" + fx.make_random_bytes(500, seed=5)
    ev = _extract(tmp_path, "garbage.csv", data)
    assert isinstance(ev, Evidence)


# --------------------------------------------------------------------------
# WP-00 compat: "txt-first-line" source and Low band must survive
# --------------------------------------------------------------------------


def test_txt_first_line_matches_wp00_compat_shape(tmp_path: Path) -> None:
    """Mirrors WP-00's own fixture shape: a sentence-cased first line ending
    in punctuation, i.e. exactly the case WP-00's tests/core + tests/e2e
    exercise through the pipeline."""
    ev = _extract(tmp_path, "note.txt", fx.make_txt("A recovered plain text file with words.\n"))
    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert cand.source == "txt-first-line"
    assert cand.name == "A recovered plain text file with words."
    assert BAND_LOW <= cand.confidence < BAND_MEDIUM
    assert abs(cand.confidence - 0.35) < 1e-9


def test_txt_first_line_short_line_under_three_words_is_skipped(tmp_path: Path) -> None:
    ev = _extract(tmp_path, "short.txt", fx.make_txt("Hi\n\nA real line with enough words here.\n"))
    assert len(ev.candidates) == 1
    assert ev.candidates[0].name == "A real line with enough words here."


def test_txt_title_like_line_bumps_to_medium(tmp_path: Path) -> None:
    """Short, no trailing punctuation, blank line after -> Medium per spec,
    but the source stays 'txt-first-line' (compat requirement)."""
    ev = _extract(tmp_path, "title.txt", fx.make_txt("Quarterly Budget Review\n\nBody text.\n"))
    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert cand.source == "txt-first-line"
    assert cand.confidence == BAND_MEDIUM


# --------------------------------------------------------------------------
# txt: log-shaped file -> log descriptor, not a first-line candidate
# --------------------------------------------------------------------------


def test_log_shaped_txt_gets_log_descriptor(tmp_path: Path) -> None:
    ev = _extract(tmp_path, "app.log.txt", fx.make_log_txt(n=50))
    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert cand.source == "txt-log"
    assert cand.name.startswith("log 2023-01-02")
    assert "first_line" not in ev.fields


# --------------------------------------------------------------------------
# txt: UTF-16LE with BOM
# --------------------------------------------------------------------------


def test_utf16le_bom_txt_decodes_and_sets_encoding(tmp_path: Path) -> None:
    data = fx.make_utf16le_txt("Hello from a UTF-16 encoded recovered file\n", bom=True)
    ev = _extract(tmp_path, "utf16.txt", data)
    assert "utf-16" in ev.fields.get("encoding", "").lower().replace("_", "-")
    assert len(ev.candidates) == 1
    assert ev.candidates[0].name == "Hello from a UTF-16 encoded recovered file"
    assert "﻿" not in ev.candidates[0].name


# --------------------------------------------------------------------------
# html
# --------------------------------------------------------------------------


def test_html_with_title_is_high_confidence(tmp_path: Path) -> None:
    ev = _extract(tmp_path, "page.html", fx.make_html(title="Annual Report 2020"))
    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert cand.name == "Annual Report 2020"
    assert cand.source == "html-title"
    assert cand.confidence == BAND_HIGH


def test_html_generic_title_falls_back_to_h1(tmp_path: Path) -> None:
    ev = _extract(tmp_path, "page.html", fx.make_html(title="Untitled", h1="Real Heading Here"))
    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert cand.source == "html-h1"
    assert cand.name == "Real Heading Here"
    assert BAND_MEDIUM <= cand.confidence < BAND_HIGH


def test_html_bare_domain_title_is_rejected(tmp_path: Path) -> None:
    ev = _extract(tmp_path, "page.html", fx.make_html(title="example.com"))
    assert not any(c.source == "html-title" for c in ev.candidates)


def test_html_no_title_or_h1_falls_back_to_visible_text(tmp_path: Path) -> None:
    ev = _extract(
        tmp_path,
        "page.html",
        fx.make_html(body="Just some ordinary visible page text right here today."),
    )
    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert cand.source == "html-text"
    assert cand.confidence < BAND_MEDIUM


# --------------------------------------------------------------------------
# md
# --------------------------------------------------------------------------


def test_md_front_matter_title_is_high_heading_is_medium(tmp_path: Path) -> None:
    fm_ev = _extract(tmp_path, "a.md", fx.make_md_front_matter("My Doc Title"))
    assert len(fm_ev.candidates) == 1
    assert fm_ev.candidates[0].source == "md-front-matter-title"
    assert fm_ev.candidates[0].confidence == BAND_HIGH
    assert fm_ev.candidates[0].name == "My Doc Title"

    heading_ev = _extract(tmp_path, "b.md", fx.make_md_heading("My Heading Here"))
    assert len(heading_ev.candidates) == 1
    assert heading_ev.candidates[0].source == "md-heading"
    assert abs(heading_ev.candidates[0].confidence - 0.7) < 1e-9
    assert heading_ev.candidates[0].name == "My Heading Here"


def test_md_setext_heading_is_medium(tmp_path: Path) -> None:
    ev = _extract(tmp_path, "c.md", fx.make_md_setext("Setext Style Title"))
    assert len(ev.candidates) == 1
    assert ev.candidates[0].source == "md-heading"
    assert ev.candidates[0].name == "Setext Style Title"


def test_md_front_matter_without_title_falls_back_to_first_line(tmp_path: Path) -> None:
    """Front matter present (so content classifies as md) but with no
    ``title:`` key and no heading anywhere -- falls back to the first wordy
    line, still tagged as an md-family source."""
    data = fx.make_txt(
        "---\nauthor: someone\n---\n\nJust a plain paragraph with several words.\n"
    )
    ev = _extract(tmp_path, "d.md", data)
    assert len(ev.candidates) == 1
    assert ev.candidates[0].source == "md-first-line"
    assert ev.candidates[0].name == "Just a plain paragraph with several words."


# --------------------------------------------------------------------------
# csv
# --------------------------------------------------------------------------


def test_csv_semicolon_sniffed_medium_with_columns_field(tmp_path: Path) -> None:
    data = fx.make_csv(
        ["Name", "Amount", "Date"],
        [["Alice", "10", "2020-01-01"], ["Bob", "20", "2020-01-02"]],
        delim=";",
    )
    ev = _extract(tmp_path, "data.csv", data)
    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert cand.source == "csv-header"
    assert cand.name == "table Name Amount Date"
    assert cand.confidence == BAND_MEDIUM + 0.05
    assert ev.fields["delimiter"] == ";"
    assert ev.fields["columns"] == "Name,Amount,Date"
    assert ev.fields["approx_rows"] == "2"


def test_csv_comma_header(tmp_path: Path) -> None:
    data = fx.make_csv(["col1", "col2", "col3"], [["1", "2", "3"], ["4", "5", "6"]])
    ev = _extract(tmp_path, "data.csv", data)
    assert len(ev.candidates) == 1
    assert ev.candidates[0].source == "csv-header"
    assert ev.fields["delimiter"] == ","


def test_csv_all_numeric_first_row_skips_header_candidate(tmp_path: Path) -> None:
    data = fx.make_csv(["1", "2", "3"], [["4", "5", "6"], ["7", "8", "9"]])
    ev = _extract(tmp_path, "nohdr.csv", data)
    assert not any(c.source == "csv-header" for c in ev.candidates)
    assert ev.fields["delimiter"] == ","


# --------------------------------------------------------------------------
# json
# --------------------------------------------------------------------------


def test_json_object_with_title_key(tmp_path: Path) -> None:
    ev = _extract(tmp_path, "doc.json", fx.make_json_object({"title": "My Project", "version": 1}))
    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert cand.source == "json-title-value"
    assert cand.name == "My Project"
    assert cand.confidence == BAND_MEDIUM + 0.05
    assert "json_keys" in ev.fields


def test_json_object_without_title_key_uses_key_names(tmp_path: Path) -> None:
    ev = _extract(tmp_path, "doc.json", fx.make_json_object({"foo": 1, "bar": 2, "baz": 3}))
    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert cand.source == "json-keys"
    assert cand.name.startswith("data ")


def test_json_array_of_objects_uses_first_object_keys(tmp_path: Path) -> None:
    ev = _extract(
        tmp_path, "list.json", fx.make_json_array([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])
    )
    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert cand.source == "json-array-keys"
    assert cand.name == "data id name"


def test_json_truncated_mid_object_is_tolerant(tmp_path: Path) -> None:
    """Package acceptance criterion: truncated mid-object -> tolerant path
    still yields keys, no crash."""
    data = b'{"title": "Partial Recovered Doc", "items": [1, 2, 3'  # cut mid-array, no closing
    ev = _extract(tmp_path, "cut.json", data)
    assert isinstance(ev, Evidence)
    assert "json_keys" in ev.fields
    assert "title" in ev.fields["json_keys"]
    assert len(ev.candidates) == 1
    assert ev.candidates[0].source == "json-title-value"
    assert ev.candidates[0].name == "Partial Recovered Doc"


# --------------------------------------------------------------------------
# xml
# --------------------------------------------------------------------------


def test_xml_root_and_title_child(tmp_path: Path) -> None:
    ev = _extract(tmp_path, "doc.xml", fx.make_xml("report", title="Sales Data"))
    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert cand.source == "xml-root-title"
    assert cand.name == "report Sales Data"
    assert cand.confidence == BAND_MEDIUM + 0.05
    assert ev.fields["xml_root"] == "report"


def test_xml_root_only_no_title_is_low_band(tmp_path: Path) -> None:
    ev = _extract(tmp_path, "doc.xml", fx.make_xml("catalog"))
    assert len(ev.candidates) == 1
    cand = ev.candidates[0]
    assert cand.source == "xml-root"
    assert cand.name == "catalog"
    assert cand.confidence < BAND_MEDIUM
