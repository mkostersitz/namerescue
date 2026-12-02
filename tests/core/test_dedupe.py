"""De-duplication flow: canonical choice, analyze-once, skip/quarantine."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from namerescue import cli
from namerescue.core import analyze, apply, dedupe, identify, inventory, propose, scan
from namerescue.core.inventory import Record
from tests.fixtures.make_fixtures import make_txt


def _rec(src: str, *, sha: str = "a" * 64, type_: str = "docx", conf: float = 0.9,
         damaged: bool = False, status: str = inventory.STATUS_ANALYZED, size: int = 100) -> Record:
    return Record(
        id=sha[:8], src=src, size=size, mtime="2019-01-01T00:00:00", sha256=sha, type=type_,
        ext=".docx", evidence={}, candidates=[{"name": "N", "confidence": conf, "source": "t"}],
        damaged=damaged, status=status,
    )


# --- canonical choice -------------------------------------------------------


def test_looks_random_name() -> None:
    assert dedupe.looks_random_name("E:/r/da39a3ee5e6b4b0d3255bfef95601890afd80709.mov")
    assert dedupe.looks_random_name("E:/r/f1234567.dat")
    assert dedupe.looks_random_name("E:/r/FILE0001.CHK")
    assert not dedupe.looks_random_name("E:/r/Holiday 2019.mov")
    assert not dedupe.looks_random_name("E:/r/IMG_0001.MOV")


def test_canonical_prefers_applied_then_typed_intact_confident_named() -> None:
    applied = _rec("E:/r/z.docx", status=inventory.STATUS_APPLIED, type_="unknown", conf=0.0)
    typed = _rec("E:/r/a.docx")
    assert dedupe.pick_canonical([typed, applied]) is applied

    unknown = _rec("E:/r/a.docx", type_="unknown")
    assert dedupe.pick_canonical([unknown, typed]) is typed

    damaged = _rec("E:/r/a.docx", damaged=True)
    assert dedupe.pick_canonical([damaged, typed]) is typed

    weak = _rec("E:/r/a.docx", conf=0.3)
    assert dedupe.pick_canonical([weak, typed]) is typed

    hashy = _rec("E:/r/f1234567.docx")
    human = _rec("E:/r/Report.docx")
    assert dedupe.pick_canonical([hashy, human]) is human


def test_canonical_is_deterministic_regardless_of_order() -> None:
    a, b = _rec("E:/r/b.docx"), _rec("E:/r/a.docx")
    assert dedupe.pick_canonical([a, b]) is dedupe.pick_canonical([b, a])


# --- helpers ----------------------------------------------------------------


def _tree(src: Path) -> None:
    (src / "one").mkdir(parents=True)
    (src / "two").mkdir()
    same = make_txt("Board meeting minutes, identical content.\n")
    (src / "one" / "f1234567.CHK").write_bytes(same)   # junk name
    (src / "two" / "Minutes.txt").write_bytes(same)    # meaningful name -> canonical
    (src / "one" / "other.CHK").write_bytes(make_txt("Different unrelated text document.\n"))


def _through_analyze(src: Path, work: Path) -> None:
    scan.run(str(src), str(work))
    identify.run(str(work))
    analyze.run(str(work))


def _plan(work: Path) -> list[dict[str, str]]:
    with (work / "plan.csv").open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


# --- analyze once -----------------------------------------------------------


def test_analyze_extracts_once_per_group_and_shares_results(tmp_path: Path, monkeypatch) -> None:
    src, work = tmp_path / "src", tmp_path / "work"
    _tree(src)
    scan.run(str(src), str(work))
    identify.run(str(work))

    from namerescue.extractors import text as text_mod  # any extractor that handles txt

    calls: list[str] = []
    real = text_mod.EXTRACTOR.extract

    def counting(path: str, size: int):
        calls.append(path)
        return real(path, size)

    monkeypatch.setattr(text_mod.EXTRACTOR, "extract", counting)
    analyzed, errors = analyze.run(str(work))
    assert errors == 0 and analyzed == 3
    assert len(calls) == 2  # 3 files, but one group of two identical ones

    recs = inventory.read_records(work / "inventory.jsonl")
    twins = [r for r in recs if r.src.endswith(("f1234567.CHK", "Minutes.txt"))]
    assert twins[0].candidates == twins[1].candidates
    assert all(r.status == inventory.STATUS_ANALYZED for r in recs)


def test_analyze_once_can_be_disabled(tmp_path: Path, monkeypatch) -> None:
    src, work = tmp_path / "src", tmp_path / "work"
    _tree(src)
    scan.run(str(src), str(work))
    identify.run(str(work))
    (work / "config.toml").write_text("[dedupe]\nanalyze_once = false\n", encoding="utf-8")

    from namerescue.extractors import text as text_mod

    calls: list[str] = []
    real = text_mod.EXTRACTOR.extract
    monkeypatch.setattr(
        text_mod.EXTRACTOR, "extract", lambda p, s: (calls.append(p), real(p, s))[1]
    )
    analyze.run(str(work))
    assert len(calls) == 3


# --- propose: skip / quarantine --------------------------------------------


def test_skip_mode_names_only_the_best_copy(tmp_path: Path) -> None:
    src, work = tmp_path / "src", tmp_path / "work"
    _tree(src)
    _through_analyze(src, work)
    counts = propose.run(str(work))
    assert counts["duplicates"] == 1
    rows = {Path(r["src"]).name: r for r in _plan(work)}
    assert rows["Minutes.txt"]["action"] == "rename"       # human-named copy wins
    assert rows["f1234567.CHK"]["action"] == "skip"
    assert rows["f1234567.CHK"]["source"].startswith("duplicate_of:")


def test_quarantine_mode_files_redundant_copies_under_duplicates_folder(tmp_path: Path) -> None:
    src, work = tmp_path / "src", tmp_path / "work"
    _tree(src)
    _through_analyze(src, work)
    propose.run(str(work), duplicates="quarantine")
    rows = {Path(r["src"]).name: r for r in _plan(work)}
    dup = rows["f1234567.CHK"]
    assert dup["action"] == "rename"
    assert dup["dest_dir"].startswith("_duplicates/")
    assert dup["source"].startswith("duplicate_of:")
    assert not rows["Minutes.txt"]["dest_dir"].startswith("_duplicates")


def test_switching_mode_on_rerun_reevaluates_skipped_duplicates(tmp_path: Path) -> None:
    src, work = tmp_path / "src", tmp_path / "work"
    _tree(src)
    _through_analyze(src, work)
    propose.run(str(work))                                  # skip
    propose.run(str(work), duplicates="quarantine")         # now quarantine
    rows = {Path(r["src"]).name: r for r in _plan(work)}
    assert rows["f1234567.CHK"]["action"] == "rename"
    propose.run(str(work), duplicates="skip")               # and back
    rows = {Path(r["src"]).name: r for r in _plan(work)}
    assert rows["f1234567.CHK"]["action"] == "skip"


def test_invalid_duplicates_mode_is_rejected(tmp_path: Path) -> None:
    src, work = tmp_path / "src", tmp_path / "work"
    _tree(src)
    _through_analyze(src, work)
    with pytest.raises(ValueError):
        propose.run(str(work), duplicates="delete")


def test_quarantine_apply_rename_moves_and_undo_restores(tmp_path: Path) -> None:
    src, work = tmp_path / "src", tmp_path / "work"
    _tree(src)
    before = sorted(p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file())
    _through_analyze(src, work)
    propose.run(str(work), duplicates="quarantine")
    counts = apply.run(str(work / "plan.csv"), mode="rename", yes=True)
    assert counts["errors"] == 0 and counts["applied"] == 3
    moved = sorted(p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file())
    assert any(f.startswith("_duplicates/") for f in moved)
    assert sum(1 for f in moved if f.startswith("_duplicates/")) == 1  # only the redundant one

    apply.undo(str(work / "journal.jsonl"), yes=True)
    assert sorted(p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file()) == before
    assert not (src / "_duplicates").exists()


def test_already_applied_copy_stays_canonical_on_later_runs(tmp_path: Path) -> None:
    """A copy filed in an earlier run is the canonical one; a newly found
    duplicate of it must not displace it."""
    keep = _rec("E:/r/old.docx", status=inventory.STATUS_APPLIED)
    new = _rec("E:/r/new.docx", conf=1.0)
    work = tmp_path / "work"
    inventory.write_records(work / "inventory.jsonl", [keep, new])
    counts = propose.run(str(work))
    assert counts["duplicates"] == 1
    got = {r.src: r for r in inventory.read_records(work / "inventory.jsonl")}
    assert got["E:/r/new.docx"].status == inventory.STATUS_SKIPPED
    assert got["E:/r/new.docx"].duplicate_of == keep.id


# --- dedupe command ---------------------------------------------------------


def test_dedupe_run_writes_csv_and_changes_nothing(tmp_path: Path) -> None:
    src, work = tmp_path / "src", tmp_path / "work"
    _tree(src)
    scan.run(str(src), str(work))
    inv_before = (work / "inventory.jsonl").read_bytes()
    files_before = sorted(p.name for p in src.rglob("*") if p.is_file())

    res = dedupe.run(str(work))
    assert res["groups"] == 1 and res["redundant"] == 1
    assert res["reclaimable_bytes"] > 0
    with (work / "duplicates.csv").open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["role"] for r in rows] == ["keep", "duplicate"]
    assert Path(rows[0]["src"]).name == "Minutes.txt"
    assert (work / "inventory.jsonl").read_bytes() == inv_before
    assert sorted(p.name for p in src.rglob("*") if p.is_file()) == files_before


def test_cli_dedupe_and_propose_duplicates_flag(tmp_path: Path, capsys) -> None:
    src, work = tmp_path / "src", tmp_path / "work"
    _tree(src)
    _through_analyze(src, work)
    assert cli.main(["dedupe", "--work", str(work)]) == 0
    assert "1 duplicate group(s)" in capsys.readouterr().out
    assert cli.main(["propose", "--work", str(work), "--duplicates", "quarantine"]) == 0
    assert any(r["dest_dir"].startswith("_duplicates/") for r in _plan(work))


def test_report_lists_groups_with_kept_copy_and_reclaimable(tmp_path: Path) -> None:
    from namerescue.core import report

    src, work = tmp_path / "src", tmp_path / "work"
    _tree(src)
    _through_analyze(src, work)
    propose.run(str(work))
    html = Path(report.run(str(work))).read_text(encoding="utf-8")
    assert "1 duplicate group(s)" in html
    assert "Minutes.txt" in html and "f1234567.CHK" in html
    assert "reclaimable" in html


def test_skipping_one_quarantined_copy_does_not_mark_it_applied(tmp_path: Path) -> None:
    """Duplicates share an id; applying one must not flip the others."""
    src, work = tmp_path / "src", tmp_path / "work"
    _tree(src)
    _through_analyze(src, work)
    propose.run(str(work), duplicates="quarantine")
    plan = work / "plan.csv"
    with plan.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        if r["src"].endswith("f1234567.CHK"):
            r["action"] = "skip"
    with plan.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    apply.run(str(plan), mode="rename", yes=True)
    recs = {r.id + Path(r.src).name: r for r in inventory.read_records(work / "inventory.jsonl")}
    moved = [r for r in recs.values() if r.status == inventory.STATUS_APPLIED]
    kept = [r for r in recs.values() if r.status == inventory.STATUS_PROPOSED]
    assert len(moved) == 2 and len(kept) == 1
    assert kept[0].src.endswith("f1234567.CHK")  # skipped copy was not touched


def test_copy_marks_and_preference_for_fewest_suffixes() -> None:
    assert dedupe.copy_marks("E:/r/IMG_0208.MOV") == 0
    assert dedupe.copy_marks("E:/r/IMG_0208(3).MOV") == 1
    assert dedupe.copy_marks("E:/r/IMG_0208(3)(2).MOV") == 2
    assert dedupe.copy_marks("E:/r/Holiday (2019) final.MOV") == 0  # not trailing
    recs = [_rec("E:/r/IMG_0208(3)(2).MOV"), _rec("E:/r/IMG_0208(3).MOV"), _rec("E:/r/IMG_0208.MOV")]
    assert dedupe.pick_canonical(recs).src == "E:/r/IMG_0208.MOV"
    assert dedupe.pick_canonical(recs[:2]).src == "E:/r/IMG_0208(3).MOV"
