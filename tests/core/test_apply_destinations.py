"""Re-running ``apply`` against a different destination (copy mode)."""

from __future__ import annotations

import json
from pathlib import Path

from namerescue.core import analyze, apply, identify, inventory, propose, scan
from tests.fixtures.make_fixtures import make_txt


def _setup(tmp_path: Path) -> tuple[Path, Path]:
    src, work = tmp_path / "src", tmp_path / "work"
    src.mkdir()
    (src / "A.CHK").write_bytes(make_txt("First unique document about budgets.\n"))
    (src / "B.CHK").write_bytes(make_txt("Second unique document about holidays.\n"))
    scan.run(str(src), str(work))
    identify.run(str(work))
    analyze.run(str(work))
    propose.run(str(work))
    return src, work


def _files(base: Path) -> list[str]:
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file())


def test_copy_to_a_new_destination_copies_everything_again(tmp_path: Path) -> None:
    src, work = _setup(tmp_path)
    plan = str(work / "plan.csv")
    first, second = tmp_path / "out1", tmp_path / "out2"

    r1 = apply.run(plan, mode="copy", dest=str(first), yes=True)
    assert r1["applied"] == 2 and r1["already"] == 0
    # Same plan, same destination: nothing to do.
    again = apply.run(plan, mode="copy", dest=str(first), yes=True)
    assert again["applied"] == 0 and again["already"] == 2
    # New destination: a fresh, complete copy -- not "already done".
    r2 = apply.run(plan, mode="copy", dest=str(second), yes=True)
    assert r2["applied"] == 2 and r2["already"] == 0
    assert _files(first) == _files(second) and len(_files(second)) == 2

    # Undo reverses every journaled copy (both destinations).
    undo = apply.undo(str(work / "journal.jsonl"), yes=True)
    assert undo["undone"] == 4
    assert list(first.iterdir()) == [] and list(second.iterdir()) == []


def test_copy_mode_leaves_records_proposed_and_repropose_refreshes_them(tmp_path: Path) -> None:
    src, work = _setup(tmp_path)
    apply.run(str(work / "plan.csv"), mode="copy", dest=str(tmp_path / "out"), yes=True)
    recs = inventory.read_records(work / "inventory.jsonl")
    assert {r.status for r in recs} == {inventory.STATUS_PROPOSED}

    # Records stuck as "applied" by an older version are picked up again as
    # long as their source still exists (i.e. they were only copied).
    for r in recs:
        r.status = inventory.STATUS_APPLIED
        r.proposed = "stale name.txt"
    inventory.write_records(work / "inventory.jsonl", recs)
    counts = propose.run(str(work))
    assert counts["proposed"] == 2
    got = inventory.read_records(work / "inventory.jsonl")
    assert all(r.proposed != "stale name.txt" for r in got)


def test_moved_records_stay_applied(tmp_path: Path) -> None:
    src, work = _setup(tmp_path)
    apply.run(str(work / "plan.csv"), mode="rename", yes=True)
    assert {r.status for r in inventory.read_records(work / "inventory.jsonl")} == {
        inventory.STATUS_APPLIED
    }
    counts = propose.run(str(work))          # src paths are stale: must not re-propose
    assert counts["proposed"] == 0


def test_legacy_journal_entries_without_base_do_not_block_a_new_dest(tmp_path: Path) -> None:
    src, work = _setup(tmp_path)
    propose.run(str(work), flat=True)   # older versions only produced flat copies
    plan = str(work / "plan.csv")
    old = tmp_path / "old"
    apply.run(plan, mode="copy", dest=str(old), yes=True)
    # Rewrite the journal the way older versions did (no "base" field).
    jp = work / "journal.jsonl"
    lines = [json.loads(line) for line in jp.read_text(encoding="utf-8").splitlines()]
    for e in lines:
        e.pop("base", None)
    jp.write_text("\n".join(json.dumps(e) for e in lines) + "\n", encoding="utf-8")

    same = apply.run(plan, mode="copy", dest=str(old), yes=True)
    assert same["already"] == 2                      # legacy entry still recognised for its own dest
    new = apply.run(plan, mode="copy", dest=str(tmp_path / "new"), yes=True)
    assert new["applied"] == 2 and new["already"] == 0
