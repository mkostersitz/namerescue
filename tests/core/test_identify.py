"""``identify`` unit tests (SPEC 4.4/WP-00 acceptance #6).

Builds each fixture type and asserts ``namerescue.core.identify.detect``
returns the expected canonical type. Also covers the ``run()`` stage
against a small inventory to check status transitions.
"""

from __future__ import annotations

from pathlib import Path

from namerescue.core import identify, inventory
from namerescue.core.inventory import Record
from tests.fixtures.make_fixtures import (
    make_fake_docx,
    make_fake_ole_doc,
    make_mp3_with_id3,
    make_pdf_with_garbage,
    make_plain_zip,
    make_random_bytes,
    make_txt,
)


def test_detect_fake_docx(tmp_path: Path) -> None:
    p = make_fake_docx(tmp_path / "f81A3C.bin", title="Board minutes")
    type_id, conf = identify.detect(p)
    assert type_id == "docx"
    assert conf >= 0.85


def test_detect_plain_zip(tmp_path: Path) -> None:
    p = make_plain_zip(tmp_path / "recovered_0005.tmp")
    type_id, conf = identify.detect(p)
    assert type_id == "zip"
    assert conf > 0.0


def test_detect_fake_ole_doc(tmp_path: Path) -> None:
    p = make_fake_ole_doc(tmp_path / "FILE0006.CHK")
    type_id, conf = identify.detect(p)
    assert type_id == "doc"
    assert conf >= 0.85


def test_detect_pdf_with_leading_garbage(tmp_path: Path) -> None:
    p = make_pdf_with_garbage(tmp_path / "f9B2E1.dat", lead=512)
    type_id, conf = identify.detect(p)
    assert type_id == "pdf"
    assert conf > 0.0


def test_detect_mp3_with_id3(tmp_path: Path) -> None:
    p = make_mp3_with_id3(tmp_path / "recovered_0008")
    type_id, conf = identify.detect(p)
    assert type_id == "mp3"
    assert conf >= 0.85


def test_detect_plain_text(tmp_path: Path) -> None:
    p = tmp_path / "FILE0001.CHK"
    p.write_bytes(make_txt("The quick brown fox jumps over the lazy dog.\n"))
    type_id, conf = identify.detect(p)
    assert type_id == "txt"


def test_detect_random_bytes_is_unknown(tmp_path: Path) -> None:
    p = make_random_bytes(tmp_path / "FILE0009.CHK", 2048)
    type_id, conf = identify.detect(p)
    assert type_id == "unknown"
    assert conf == 0.0


def test_detect_empty_file_is_unknown(tmp_path: Path) -> None:
    p = tmp_path / "empty.bin"
    p.write_bytes(b"")
    type_id, conf = identify.detect(p)
    assert type_id == "unknown"
    assert conf == 0.0


def test_detect_pdf_with_zero_lead_is_high_confidence(tmp_path: Path) -> None:
    p = make_pdf_with_garbage(tmp_path / "clean.pdf", lead=0)
    type_id, conf = identify.detect(p)
    assert type_id == "pdf"
    assert conf == 0.95


# --------------------------------------------------------------------------
# identify.run() stage: status transitions + field population
# --------------------------------------------------------------------------


def test_run_identifies_scanned_records_and_sets_fields(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    src = tmp_path / "FILE0001.CHK"
    src.write_bytes(make_txt("A recovered plain text file with words.\n"))

    inv_path = work_dir / "inventory.jsonl"
    rec = Record(
        id="deadbeef",
        src=src.as_posix(),
        size=src.stat().st_size,
        mtime="2020-01-01T00:00:00",
        sha256="d" * 64,
        status=inventory.STATUS_SCANNED,
    )
    inventory.write_records(inv_path, [rec])

    n = identify.run(str(work_dir))
    assert n == 1

    records = inventory.read_records(inv_path)
    assert len(records) == 1
    got = records[0]
    assert got.type == "txt"
    assert got.ext == ".txt"
    assert got.mime == "text/plain"
    assert got.status == inventory.STATUS_IDENTIFIED
    assert got.id_confidence > 0.0


def test_run_skips_already_identified_without_force(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    src = tmp_path / "f.txt"
    src.write_bytes(make_txt("content\n"))
    inv_path = work_dir / "inventory.jsonl"
    rec = Record(
        id="aaaaaaaa",
        src=src.as_posix(),
        size=src.stat().st_size,
        mtime="2020-01-01T00:00:00",
        sha256="a" * 64,
        type="docx",  # deliberately wrong, to prove it is left alone
        status=inventory.STATUS_IDENTIFIED,
    )
    inventory.write_records(inv_path, [rec])

    n = identify.run(str(work_dir))
    assert n == 0
    records = inventory.read_records(inv_path)
    assert records[0].type == "docx"  # untouched


def test_run_force_reidentifies(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    src = tmp_path / "f.txt"
    src.write_bytes(make_txt("content\n"))
    inv_path = work_dir / "inventory.jsonl"
    rec = Record(
        id="aaaaaaaa",
        src=src.as_posix(),
        size=src.stat().st_size,
        mtime="2020-01-01T00:00:00",
        sha256="a" * 64,
        type="docx",
        status=inventory.STATUS_IDENTIFIED,
    )
    inventory.write_records(inv_path, [rec])

    n = identify.run(str(work_dir), force=True)
    assert n == 1
    records = inventory.read_records(inv_path)
    assert records[0].type == "txt"
