"""``propose`` unit tests: collisions, duplicates, floor names (SPEC 4.6,
WP-00 acceptance #3).

Records are constructed directly (bypassing scan/identify/analyze) since
propose only cares about ``status``, ``candidates``, ``evidence``, ``type``,
``ext``, ``sha256``, ``mtime`` and ``id``. Propose reads
``<work_dir>/inventory.jsonl`` -- we write it there first via
``inventory.write_records``.
"""

from __future__ import annotations

import csv
from pathlib import Path

from namerescue.core import inventory, propose
from namerescue.core.inventory import Record


def _mk(
    *,
    id_: str,
    src: str,
    sha256: str,
    type_: str = "docx",
    ext: str = ".docx",
    candidates: list[dict] | None = None,
    status: str = inventory.STATUS_ANALYZED,
    mtime: str = "2019-03-12T14:02:11",
) -> Record:
    return Record(
        id=id_,
        src=src,
        size=1024,
        mtime=mtime,
        sha256=sha256,
        type=type_,
        mime="",
        ext=ext,
        id_confidence=0.9,
        evidence={},
        candidates=candidates or [],
        damaged=False,
        error=None,
        status=status,
    )


def _write_inv(work_dir: Path, records: list[Record]) -> Path:
    inv_path = work_dir / "inventory.jsonl"
    inventory.write_records(inv_path, records)
    return inv_path


# --------------------------------------------------------------------------
# Collision suite: two records whose best candidate is the same stem.
# --------------------------------------------------------------------------


def test_collision_gets_numeric_suffix(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    same_dir = (tmp_path / "restore").as_posix()

    r1 = _mk(
        id_="aaaa1111",
        src=f"{same_dir}/FILE0001.CHK",
        sha256="a" * 64,
        candidates=[{"name": "Report", "confidence": 0.9, "source": "test"}],
    )
    r2 = _mk(
        id_="bbbb2222",
        src=f"{same_dir}/FILE0002.CHK",
        sha256="b" * 64,
        candidates=[{"name": "Report", "confidence": 0.88, "source": "test"}],
    )
    _write_inv(work_dir, [r1, r2])

    counts = propose.run(str(work_dir))
    assert counts["proposed"] == 2
    assert counts["duplicates"] == 0

    records = {r.id: r for r in inventory.read_records(work_dir / "inventory.jsonl")}
    assert records["aaaa1111"].proposed == "Report.docx"
    assert records["bbbb2222"].proposed == "Report (2).docx"
    assert records["aaaa1111"].status == inventory.STATUS_PROPOSED
    assert records["bbbb2222"].status == inventory.STATUS_PROPOSED


def test_collision_third_record_gets_next_suffix(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    same_dir = (tmp_path / "restore").as_posix()

    records_in = [
        _mk(
            id_=f"id{i:06d}",
            src=f"{same_dir}/FILE{i:04d}.CHK",
            sha256=f"{i:064d}",
            candidates=[{"name": "Report", "confidence": 0.9 - i * 0.01, "source": "test"}],
        )
        for i in range(3)
    ]
    _write_inv(work_dir, records_in)

    propose.run(str(work_dir))
    records = {r.id: r for r in inventory.read_records(work_dir / "inventory.jsonl")}
    proposed_names = sorted(r.proposed for r in records.values())
    assert proposed_names == ["Report (2).docx", "Report (3).docx", "Report.docx"]


def test_no_collision_when_stems_differ(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    same_dir = (tmp_path / "restore").as_posix()

    r1 = _mk(
        id_="aaaa1111",
        src=f"{same_dir}/FILE0001.CHK",
        sha256="a" * 64,
        candidates=[{"name": "Report A", "confidence": 0.9, "source": "test"}],
    )
    r2 = _mk(
        id_="bbbb2222",
        src=f"{same_dir}/FILE0002.CHK",
        sha256="b" * 64,
        candidates=[{"name": "Report B", "confidence": 0.9, "source": "test"}],
    )
    _write_inv(work_dir, [r1, r2])

    propose.run(str(work_dir))
    records = {r.id: r for r in inventory.read_records(work_dir / "inventory.jsonl")}
    assert records["aaaa1111"].proposed == "Report A.docx"
    assert records["bbbb2222"].proposed == "Report B.docx"


# --------------------------------------------------------------------------
# Duplicate suite: two records, same sha256.
# --------------------------------------------------------------------------


def test_duplicate_sha256_marks_second_as_skipped(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    same_dir = (tmp_path / "restore").as_posix()

    canonical = _mk(
        id_="aaaa1111",
        src=f"{same_dir}/FILE0001.CHK",
        sha256="c" * 64,
        candidates=[{"name": "Original", "confidence": 0.9, "source": "test"}],
    )
    dup = _mk(
        id_="aaaa1111",  # same content -> propose spec: id = first 8 of sha256, so identical
        src=f"{same_dir}/FILE0002.CHK",
        sha256="c" * 64,
        candidates=[{"name": "Original Copy", "confidence": 0.9, "source": "test"}],
    )
    _write_inv(work_dir, [canonical, dup])

    counts = propose.run(str(work_dir))
    assert counts["duplicates"] == 1
    assert counts["proposed"] == 1

    records = inventory.read_records(work_dir / "inventory.jsonl")
    by_src = {r.src: r for r in records}
    first = by_src[f"{same_dir}/FILE0001.CHK"]
    second = by_src[f"{same_dir}/FILE0002.CHK"]

    assert first.proposed == "Original.docx"
    assert first.status == inventory.STATUS_PROPOSED
    assert first.duplicate_of is None

    assert second.proposed is None
    assert second.status == inventory.STATUS_SKIPPED
    assert second.duplicate_of == first.id


def test_duplicate_plan_csv_marks_skip_action(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    same_dir = (tmp_path / "restore").as_posix()

    canonical = _mk(
        id_="aaaa1111",
        src=f"{same_dir}/FILE0001.CHK",
        sha256="c" * 64,
        candidates=[{"name": "Original", "confidence": 0.9, "source": "test"}],
    )
    dup = _mk(
        id_="aaaa1111",
        src=f"{same_dir}/FILE0002.CHK",
        sha256="c" * 64,
        candidates=[{"name": "Original Copy", "confidence": 0.9, "source": "test"}],
    )
    _write_inv(work_dir, [canonical, dup])
    propose.run(str(work_dir))

    plan_path = work_dir / "plan.csv"
    assert plan_path.exists()
    with plan_path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0] == {
        "id": "aaaa1111", "src": f"{same_dir}/FILE0001.CHK", "proposed": "Original.docx",
        "action": "rename", "confidence": "0.9", "source": "test", "group": "",
        "dest_dir": "docx", "root": same_dir,
    }
    dup_row = rows[1]
    assert dup_row["action"] == "skip"
    assert dup_row["proposed"] == ""
    assert dup_row["source"] == "duplicate_of:aaaa1111"


def test_three_way_duplicate_only_first_is_canonical(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    same_dir = (tmp_path / "restore").as_posix()
    records_in = [
        _mk(
            id_="aaaa1111",
            src=f"{same_dir}/FILE000{i}.CHK",
            sha256="e" * 64,
            candidates=[{"name": f"Copy{i}", "confidence": 0.9, "source": "test"}],
        )
        for i in range(3)
    ]
    _write_inv(work_dir, records_in)

    counts = propose.run(str(work_dir))
    assert counts["duplicates"] == 2
    assert counts["proposed"] == 1

    records = inventory.read_records(work_dir / "inventory.jsonl")
    skipped = [r for r in records if r.status == inventory.STATUS_SKIPPED]
    proposed = [r for r in records if r.status == inventory.STATUS_PROPOSED]
    assert len(skipped) == 2
    assert len(proposed) == 1
    for r in skipped:
        assert r.duplicate_of == proposed[0].id


# --------------------------------------------------------------------------
# Floor-name suite: no candidates, no template -> "{type} {date} {id8}".
# --------------------------------------------------------------------------


def test_floor_name_format_when_no_candidates(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    same_dir = (tmp_path / "restore").as_posix()

    rec = _mk(
        id_="9bdadde3",
        src=f"{same_dir}/f9B2E1.dat",
        sha256="f" * 64,
        type_="pdf",
        ext=".pdf",
        candidates=[],  # nothing usable
        mtime="2026-07-08T10:00:00",
    )
    _write_inv(work_dir, [rec])

    counts = propose.run(str(work_dir))
    assert counts["floor"] == 1

    got = inventory.read_records(work_dir / "inventory.jsonl")[0]
    assert got.proposed == "pdf 2026-07-08 9bdadde3.pdf"


def test_floor_name_no_date_falls_back_to_nodate(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    same_dir = (tmp_path / "restore").as_posix()
    rec = _mk(
        id_="abc12345",
        src=f"{same_dir}/f.dat",
        sha256="1" * 64,
        type_="pdf",
        ext=".pdf",
        candidates=[],
        mtime="",
    )
    _write_inv(work_dir, [rec])
    propose.run(str(work_dir))
    got = inventory.read_records(work_dir / "inventory.jsonl")[0]
    assert got.proposed == "pdf nodate abc12345.pdf"


def test_unanalyzed_records_are_left_alone(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    same_dir = (tmp_path / "restore").as_posix()
    rec = _mk(
        id_="aaaa1111",
        src=f"{same_dir}/FILE0001.CHK",
        sha256="a" * 64,
        status=inventory.STATUS_IDENTIFIED,  # not yet analyzed
    )
    _write_inv(work_dir, [rec])

    counts = propose.run(str(work_dir))
    assert counts["proposed"] == 0
    got = inventory.read_records(work_dir / "inventory.jsonl")[0]
    assert got.proposed is None
    assert got.status == inventory.STATUS_IDENTIFIED
