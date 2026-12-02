"""Unknown-file handling: moov-signature typing, grouping, ``.___`` naming."""

from __future__ import annotations

import os
from pathlib import Path

from namerescue.core import identify, inventory, isobmff, propose
from namerescue.core.inventory import Record
from tests.extractors import _apple_fixtures as ax


def _rec(src: Path, *, group: str = "", type_: str = "unknown", sha: str = "a" * 64,
         id_: str = "aaaa1111") -> Record:
    return Record(
        id=id_, src=src.as_posix(), size=src.stat().st_size if src.exists() else 0,
        mtime="2019-03-12T14:02:11", sha256=sha, type=type_, mime="", ext="",
        id_confidence=0.0, evidence={}, candidates=[], damaged=False, error=None,
        status=inventory.STATUS_ANALYZED, group=group,
    )


# --- isobmff ---------------------------------------------------------------


def test_find_moov_requires_strict_signature() -> None:
    assert isobmff.find_moov(os.urandom(100_000)) is None
    # A bare 'moov' with no mvhd child must not match.
    assert isobmff.find_moov(b"\x00\x00\x00\x20moov" + b"x" * 40) is None
    moov = ax.build_moov(ax.APPLE_ITEMS)
    assert isobmff.find_moov(b"junk" * 100 + moov) is not None


def test_classify_moov_apple_video_is_mov() -> None:
    payload = isobmff.find_moov(ax.build_moov(ax.APPLE_ITEMS))
    assert payload is not None
    assert isobmff.classify_moov(payload)[0] == "mov"


# --- identify --------------------------------------------------------------


def test_detect_types_headless_mov_via_moov(tmp_path: Path) -> None:
    p = ax.write(tmp_path / "A1B2.bin", ax.build_headless_mov(ax.LIVE_ITEMS, junk=4096))
    type_id, conf = identify.detect(p)
    assert type_id == "mov"
    assert 0 < conf < 0.85


def test_unknown_group_classes(tmp_path: Path) -> None:
    empty = tmp_path / "e.bin"
    empty.write_bytes(b"")
    zero = tmp_path / "z.bin"
    zero.write_bytes(b"\x00" * 50_000)
    rnd = tmp_path / "r.bin"
    rnd.write_bytes(os.urandom(100_000))
    odd = tmp_path / "o.bin"
    odd.write_bytes((bytes(range(64)) * 4) * 200)  # structured, low entropy
    assert identify.unknown_group(empty) == identify.GROUP_EMPTY
    assert identify.unknown_group(zero) == identify.GROUP_ZERO
    assert identify.unknown_group(rnd) == identify.GROUP_RANDOM
    assert identify.unknown_group(odd) == identify.GROUP_OTHER


def test_identify_run_records_group(tmp_path: Path) -> None:
    from namerescue.core import scan

    src = tmp_path / "src"
    src.mkdir()
    (src / "IMG_0001.MOV").write_bytes(os.urandom(50_000))
    work = tmp_path / "work"
    scan.run(str(src), str(work))
    identify.run(str(work))
    (rec,) = inventory.read_records(work / "inventory.jsonl")
    assert rec.type == "unknown"
    assert rec.group == identify.GROUP_RANDOM


# --- propose ---------------------------------------------------------------


def test_unknown_keeps_name_and_original_extension_plus_marker(tmp_path: Path) -> None:
    d = tmp_path / "restore"
    d.mkdir()
    f = d / "IMG_0001.MOV"
    f.write_bytes(os.urandom(64))
    work = tmp_path / "work"
    inventory.write_records(work / "inventory.jsonl", [_rec(f, group=identify.GROUP_RANDOM)])
    counts = propose.run(str(work))
    assert counts["unknown"] == 1
    (rec,) = inventory.read_records(work / "inventory.jsonl")
    assert rec.proposed == "IMG_0001.MOV.___"
    assert rec.status == inventory.STATUS_PROPOSED


def test_unknown_without_extension_and_rerun_is_stable(tmp_path: Path) -> None:
    d = tmp_path / "restore"
    d.mkdir()
    f = d / "f9B2E1"
    f.write_bytes(os.urandom(64))
    work = tmp_path / "work"
    inventory.write_records(work / "inventory.jsonl", [_rec(f)])
    propose.run(str(work))
    (rec,) = inventory.read_records(work / "inventory.jsonl")
    assert rec.proposed == "f9B2E1.___"
    # Re-running propose over a file that already carries the marker must not
    # stack markers ("x.___.___").
    rec.status = inventory.STATUS_ANALYZED
    inventory.write_records(work / "inventory.jsonl", [rec])
    f2 = d / "f9B2E1.___"
    f.rename(f2)
    rec.src = f2.as_posix()
    inventory.write_records(work / "inventory.jsonl", [rec])
    propose.run(str(work))
    (rec2,) = inventory.read_records(work / "inventory.jsonl")
    assert rec2.proposed == "f9B2E1.___"


def test_unknown_name_collision_with_existing_marker_file_is_numbered(tmp_path: Path) -> None:
    d = tmp_path / "restore"
    d.mkdir()
    f = d / "IMG_1.MOV"
    f.write_bytes(b"a" * 64)
    (d / "IMG_1.MOV.___").write_bytes(b"b" * 64)  # unrelated file already there
    work = tmp_path / "work"
    inventory.write_records(work / "inventory.jsonl", [_rec(f)])
    propose.run(str(work), flat=True)
    (rec,) = inventory.read_records(work / "inventory.jsonl")
    assert rec.proposed == "IMG_1.MOV (2).___"


def test_plan_csv_has_group_column(tmp_path: Path) -> None:
    import csv

    d = tmp_path / "restore"
    d.mkdir()
    f = d / "x.dat"
    f.write_bytes(b"\x00" * 64)
    work = tmp_path / "work"
    inventory.write_records(work / "inventory.jsonl", [_rec(f, group=identify.GROUP_ZERO)])
    propose.run(str(work))
    with (work / "plan.csv").open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["group"] == identify.GROUP_ZERO
    assert rows[0]["proposed"] == "x.dat.___"


# --- report ----------------------------------------------------------------


def test_report_groups_unknown_files_by_reason(tmp_path: Path) -> None:
    from namerescue.core import report

    d = tmp_path / "restore"
    d.mkdir()
    a, b = d / "IMG_1.MOV", d / "blank.dat"
    a.write_bytes(os.urandom(64))
    b.write_bytes(b"\x00" * 64)
    work = tmp_path / "work"
    inventory.write_records(
        work / "inventory.jsonl",
        [
            _rec(a, group=identify.GROUP_RANDOM, sha="1" * 64, id_="11111111"),
            _rec(b, group=identify.GROUP_ZERO, sha="2" * 64, id_="22222222"),
        ],
    )
    propose.run(str(work))
    html = Path(report.run(str(work))).read_text(encoding="utf-8")
    for needle in (identify.GROUP_RANDOM, identify.GROUP_ZERO, "IMG_1.MOV.___", "blank.dat.___"):
        assert needle in html
