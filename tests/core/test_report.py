"""Tests for namerescue.core.report."""

from __future__ import annotations

from pathlib import Path

from namerescue.core import report
from namerescue.core.inventory import Record, write_records


def _make_records() -> list[Record]:
    normal = Record(
        id="aaaa1111",
        src="E:/restore/FILE0001.docx",
        size=1024,
        mtime="2019-03-12T14:02:11",
        sha256="a" * 64,
        type="docx",
        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ext=".docx",
        id_confidence=0.99,
        evidence={"title": "Board minutes", "_proposal_source": "ooxml-core-title"},
        candidates=[
            {"name": "2019-03-12 Board minutes", "confidence": 0.92,
             "source": "ooxml-core-title+created"},
        ],
        damaged=False,
        error=None,
        proposed="2019-03-12 Board minutes.docx",
        duplicate_of=None,
        status="proposed",
    )

    duplicate = Record(
        id="bbbb2222",
        src="E:/restore/FILE0002.docx",
        size=1024,
        mtime="2019-03-12T14:02:11",
        sha256="a" * 64,  # same hash as `normal` -> duplicate
        type="docx",
        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ext=".docx",
        id_confidence=0.99,
        evidence={},
        candidates=[],
        damaged=False,
        error=None,
        proposed=None,
        duplicate_of="aaaa1111",
        status="skipped",
    )

    unknown = Record(
        id="cccc3333",
        src="E:/restore/FILE0003.CHK",
        size=512,
        mtime="2019-01-01T00:00:00",
        sha256="c" * 64,
        type="unknown",
        mime="",
        ext="",
        id_confidence=0.0,
        evidence={},
        candidates=[],
        damaged=False,
        error=None,
        proposed=None,
        duplicate_of=None,
        status="identified",
    )

    errored = Record(
        id="dddd4444",
        src="E:/restore/FILE0004.pdf",
        size=2048,
        mtime="2020-05-06T00:00:00",
        sha256="d" * 64,
        type="pdf",
        mime="application/pdf",
        ext=".pdf",
        id_confidence=0.9,
        evidence={},
        candidates=[],
        damaged=True,
        error="truncated stream: unexpected EOF while parsing xref table",
        proposed=None,
        duplicate_of=None,
        status="error",
    )

    return [normal, duplicate, unknown, errored]


def _write_inventory(tmp_path: Path) -> Path:
    inv_path = tmp_path / "inventory.jsonl"
    write_records(inv_path, _make_records())
    return inv_path


def test_report_generates_valid_standalone_html(tmp_path: Path) -> None:
    _write_inventory(tmp_path)

    out_path = report.run(str(tmp_path))

    assert Path(out_path) == tmp_path / "report.html"
    assert Path(out_path).exists()
    text = Path(out_path).read_text(encoding="utf-8")
    assert text.strip() != ""

    lowered = text.lower()
    assert "<!doctype" in lowered or "<html" in lowered
    assert "<table" in lowered


def test_report_has_no_external_resource_references(tmp_path: Path) -> None:
    _write_inventory(tmp_path)

    out_path = report.run(str(tmp_path))
    text = Path(out_path).read_text(encoding="utf-8").lower()

    assert 'src="http' not in text
    assert 'href="http' not in text
    assert "<link" not in text
    assert "cdn." not in text


def test_report_sections_contain_expected_data(tmp_path: Path) -> None:
    _write_inventory(tmp_path)

    out_path = report.run(str(tmp_path))
    text = Path(out_path).read_text(encoding="utf-8")

    # Proposal
    assert "2019-03-12 Board minutes.docx" in text
    # Duplicate: source path + the id it duplicates
    assert "FILE0002.docx" in text
    assert "aaaa1111" in text
    # Unknown
    assert "FILE0003.CHK" in text
    # Error message
    assert "truncated stream: unexpected EOF while parsing xref table" in text


def test_report_totals_and_histogram_present(tmp_path: Path) -> None:
    _write_inventory(tmp_path)

    out_path = report.run(str(tmp_path))
    text = Path(out_path).read_text(encoding="utf-8")

    assert "Totals by type" in text
    assert "Confidence histogram" in text
    assert "docx" in text
    assert "pdf" in text


def test_report_custom_out_path(tmp_path: Path) -> None:
    _write_inventory(tmp_path)
    custom_out = tmp_path / "subdir" / "custom_report.html"

    out_path = report.run(str(tmp_path), out=str(custom_out))

    assert Path(out_path) == custom_out
    assert custom_out.exists()


def test_report_empty_work_dir_does_not_raise(tmp_path: Path) -> None:
    # No inventory.jsonl at all.
    out_path = report.run(str(tmp_path))

    assert Path(out_path).exists()
    text = Path(out_path).read_text(encoding="utf-8")
    lowered = text.lower()
    assert "<!doctype" in lowered or "<html" in lowered
    assert "<table" in lowered or "<p>" in lowered


def test_report_escapes_dangerous_strings(tmp_path: Path) -> None:
    dangerous = Record(
        id="eeee5555",
        src='E:/restore/<script>alert(1)</script>.txt',
        size=10,
        mtime="2020-01-01T00:00:00",
        sha256="e" * 64,
        type="txt",
        mime="text/plain",
        ext=".txt",
        id_confidence=0.5,
        evidence={},
        candidates=[],
        damaged=False,
        error='bad & "quoted" <tag>',
        proposed=None,
        duplicate_of=None,
        status="error",
    )
    write_records(tmp_path / "inventory.jsonl", [dangerous])

    out_path = report.run(str(tmp_path))
    text = Path(out_path).read_text(encoding="utf-8")

    assert "<script>alert(1)</script>" not in text
    assert "&lt;script&gt;" in text
