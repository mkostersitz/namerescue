"""Type-folder + preserved-structure layout (propose ``dest_dir`` + apply)."""

from __future__ import annotations

import csv
import os
from pathlib import Path

from namerescue.core import analyze, apply, identify, propose, scan
from namerescue.core.sanitize import sanitize_rel_dir
from tests.fixtures.make_fixtures import make_txt


def _tree(root: Path) -> None:
    (root / "recup_dir.1" / "2019").mkdir(parents=True)
    (root / "recup_dir.1" / "2019" / "A1.CHK").write_bytes(make_txt("Board meeting minutes, first.\n"))
    (root / "B2.CHK").write_bytes(make_txt("Another unrelated memo about budgets.\n"))
    (root / "recup_dir.2").mkdir()
    (root / "recup_dir.2" / "C3.bin").write_bytes(os.urandom(4096))


def _pipeline(src: Path, work: Path, *, flat: bool = False) -> list[dict[str, str]]:
    scan.run(str(src), str(work))
    identify.run(str(work))
    analyze.run(str(work))
    propose.run(str(work), flat=flat)
    with (work / "plan.csv").open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _files(base: Path) -> list[str]:
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file())


def test_plan_has_type_folder_and_original_structure(tmp_path: Path) -> None:
    src = tmp_path / "src"
    _tree(src)
    rows = {Path(r["src"]).name: r for r in _pipeline(src, tmp_path / "work")}
    assert rows["A1.CHK"]["dest_dir"] == "txt/recup_dir.1/2019"
    assert rows["B2.CHK"]["dest_dir"] == "txt"
    assert rows["C3.bin"]["dest_dir"] == "unknown/random/recup_dir.2"
    assert rows["C3.bin"]["proposed"] == "C3.bin.___"
    assert rows["A1.CHK"]["root"] == src.as_posix()


def test_flat_leaves_dest_dir_empty(tmp_path: Path) -> None:
    src = tmp_path / "src"
    _tree(src)
    rows = _pipeline(src, tmp_path / "work", flat=True)
    assert all(r["dest_dir"] == "" for r in rows)


def test_copy_mode_builds_folders_and_undo_removes_them(tmp_path: Path) -> None:
    src, work, dest = tmp_path / "src", tmp_path / "work", tmp_path / "out"
    _tree(src)
    before = _files(src)
    _pipeline(src, work)
    counts = apply.run(str(work / "plan.csv"), mode="copy", dest=str(dest), yes=True)
    assert counts["errors"] == 0 and counts["applied"] == 3
    got = _files(dest)
    assert any(f.startswith("txt/recup_dir.1/2019/") for f in got)
    assert any(f.startswith("txt/") and f.count("/") == 1 for f in got)
    assert any(f.startswith("unknown/random/recup_dir.2/") and f.endswith(".___") for f in got)
    assert _files(src) == before  # originals untouched

    undo = apply.undo(str(work / "journal.jsonl"), yes=True)
    assert undo["errors"] == 0
    assert list(dest.iterdir()) == []  # empty folders pruned, base kept


def test_rename_mode_moves_into_folders_under_root_and_undo_restores(tmp_path: Path) -> None:
    src, work = tmp_path / "src", tmp_path / "work"
    _tree(src)
    before = _files(src)
    _pipeline(src, work)
    counts = apply.run(str(work / "plan.csv"), mode="rename", yes=True)
    assert counts["errors"] == 0 and counts["applied"] == 3
    after = _files(src)
    assert any(f.startswith("txt/recup_dir.1/2019/") for f in after)
    assert not (src / "recup_dir.2" / "C3.bin").exists()

    apply.undo(str(work / "journal.jsonl"), yes=True)
    assert _files(src) == before
    assert not (src / "txt").exists() and not (src / "unknown").exists()


def test_plan_dest_dir_cannot_escape_base(tmp_path: Path) -> None:
    src, work, dest = tmp_path / "src", tmp_path / "work", tmp_path / "out"
    _tree(src)
    _pipeline(src, work)
    plan = work / "plan.csv"
    with plan.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
        fields = rows[0].keys()
    for r in rows:
        r["dest_dir"] = r"../../escape/..\..\x"
    with plan.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(fields))
        w.writeheader()
        w.writerows(rows)
    apply.run(str(plan), mode="copy", dest=str(dest), yes=True)
    assert not (tmp_path / "escape").exists()
    assert all(str(p).startswith(str(dest)) for p in dest.rglob("*"))


def test_old_plan_without_dest_dir_columns_still_works(tmp_path: Path) -> None:
    src, work, dest = tmp_path / "src", tmp_path / "work", tmp_path / "out"
    _tree(src)
    _pipeline(src, work)
    plan = work / "plan.csv"
    with plan.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    keep = ["id", "src", "proposed", "action", "confidence", "source"]
    with plan.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keep, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    apply.run(str(plan), mode="copy", dest=str(dest), yes=True)
    assert all("/" not in f for f in _files(dest))  # flat, as before


def test_sanitize_rel_dir() -> None:
    assert sanitize_rel_dir(r"a/b\c") == "a/b/c"
    assert sanitize_rel_dir("../../x/./y") == "x/y"
    assert sanitize_rel_dir("C:/Users") == "C/Users"
    assert sanitize_rel_dir("con/ok") == "_con/ok"
    assert sanitize_rel_dir("") == ""
