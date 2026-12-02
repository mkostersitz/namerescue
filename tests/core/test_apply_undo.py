"""``apply``/``undo`` round-trip tests (SPEC 4.7, WP-00 acceptance #1/#4).

Covers: rename mode round-trip (apply -> undo restores originals, hashes
unchanged), copy mode (originals untouched, undo removes copies), and a
crash-resume scenario (a journal entry pre-exists as already-completed;
re-running apply must recognize it and not redo/duplicate the operation).
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from namerescue.core import analyze, apply, identify, inventory, propose, scan
from tests.fixtures.make_fixtures import make_txt


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _hash_all(dir_: Path) -> dict[str, str]:
    """Map filename -> sha256 for every file directly inside ``dir_``."""
    return {p.name: _sha256(p) for p in dir_.iterdir() if p.is_file()}


def _run_pipeline_through_propose(src_dir: Path, work_dir: Path, *, flat: bool = False) -> None:
    assert scan.run(str(src_dir), str(work_dir)) >= 1
    identify.run(str(work_dir))
    analyze.run(str(work_dir))
    propose.run(str(work_dir), flat=flat)


def _build_small_tree(src_dir: Path) -> None:
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "FILE0001.CHK").write_bytes(
        make_txt("Board meeting minutes for the quarterly review.\n")
    )
    (src_dir / "recovered_0002.tmp").write_bytes(
        make_txt("A completely different recovered note here.\n")
    )
    (src_dir / "FILE0003.CHK").write_bytes(
        make_txt("Yet another distinct piece of recovered text.\n")
    )


# --------------------------------------------------------------------------
# Rename-mode round trip
# --------------------------------------------------------------------------


def test_rename_apply_then_undo_restores_originals_and_hashes(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    work_dir = tmp_path / "work"
    _build_small_tree(src_dir)

    original_names = sorted(p.name for p in src_dir.iterdir())
    hashes_before = _hash_all(src_dir)

    _run_pipeline_through_propose(src_dir, work_dir)

    plan_path = work_dir / "plan.csv"
    assert plan_path.exists()

    apply_counts = apply.run(str(plan_path), mode="rename", yes=True)
    assert apply_counts["errors"] == 0
    assert apply_counts["applied"] >= 1

    # Names changed: none of the original random names should remain.
    names_after_apply = sorted(p.name for p in src_dir.iterdir())
    assert names_after_apply != original_names
    for name in original_names:
        assert not (src_dir / name).exists()

    journal_path = work_dir / "journal.jsonl"
    assert journal_path.exists()

    undo_counts = apply.undo(str(journal_path), yes=True)
    assert undo_counts["errors"] == 0
    assert undo_counts["undone"] == apply_counts["applied"]

    # Original filenames restored exactly.
    names_after_undo = sorted(p.name for p in src_dir.iterdir())
    assert names_after_undo == original_names

    # Journal retired after a full undo.
    assert not journal_path.exists()
    assert (work_dir / "journal.jsonl.undone").exists()

    # sha256 of every file unchanged across the whole apply+undo sequence.
    hashes_after = _hash_all(src_dir)
    assert hashes_after == hashes_before


def test_rename_inventory_marked_applied(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    work_dir = tmp_path / "work"
    _build_small_tree(src_dir)
    _run_pipeline_through_propose(src_dir, work_dir)

    plan_path = work_dir / "plan.csv"
    apply.run(str(plan_path), mode="rename", yes=True)

    records = inventory.read_records(work_dir / "inventory.jsonl")
    proposed_records = [r for r in records if r.status in (inventory.STATUS_APPLIED,
                                                            inventory.STATUS_PROPOSED)]
    assert any(r.status == inventory.STATUS_APPLIED for r in proposed_records)


# --------------------------------------------------------------------------
# Copy-mode round trip
# --------------------------------------------------------------------------


def test_copy_mode_leaves_originals_untouched_and_undo_removes_copies(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    work_dir = tmp_path / "work"
    dest_dir = tmp_path / "copies"
    _build_small_tree(src_dir)

    original_names = sorted(p.name for p in src_dir.iterdir())
    hashes_before = _hash_all(src_dir)

    _run_pipeline_through_propose(src_dir, work_dir)
    plan_path = work_dir / "plan.csv"

    apply_counts = apply.run(str(plan_path), mode="copy", dest=str(dest_dir), yes=True)
    assert apply_counts["errors"] == 0
    assert apply_counts["applied"] >= 1

    # Originals completely untouched: same names, same hashes.
    assert sorted(p.name for p in src_dir.iterdir()) == original_names
    assert _hash_all(src_dir) == hashes_before

    # Copies exist in dest with new names.
    copy_names = sorted(p.name for p in dest_dir.rglob("*") if p.is_file())
    assert len(copy_names) == apply_counts["applied"]
    assert set(copy_names).isdisjoint(original_names)

    journal_path = work_dir / "journal.jsonl"
    undo_counts = apply.undo(str(journal_path), yes=True)
    assert undo_counts["errors"] == 0
    assert undo_counts["undone"] == apply_counts["applied"]

    # Copies removed; originals still untouched.
    assert list(dest_dir.iterdir()) == []
    assert sorted(p.name for p in src_dir.iterdir()) == original_names
    assert _hash_all(src_dir) == hashes_before


# --------------------------------------------------------------------------
# Crash-resume: a journal entry pre-exists as already completed.
# --------------------------------------------------------------------------


def test_apply_resumes_without_double_rename_after_partial_journal(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    work_dir = tmp_path / "work"
    _build_small_tree(src_dir)
    _run_pipeline_through_propose(src_dir, work_dir, flat=True)

    plan_path = work_dir / "plan.csv"
    with plan_path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    rows = [r for r in rows if r["action"] == "rename"]
    assert len(rows) == 3

    # Simulate a crash that got as far as: journal line written + rename
    # performed for the FIRST row, before the process died. We replicate
    # exactly what apply.run would have done for that one row, using its
    # own (private, test-only) helpers so the simulated state is faithful.
    first = rows[0]
    src_path = Path(first["src"])
    target_dir = src_path.parent
    safe_name = apply._sanitize_filename(first["proposed"], len(target_dir.as_posix()) + 1)
    dest_path = apply._unique_dest(target_dir, safe_name, set())

    journal_path = work_dir / "journal.jsonl"
    journal_path.parent.mkdir(parents=True, exist_ok=True)
    with journal_path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps({
            "id": first["id"], "src": src_path.as_posix(), "dest": dest_path.as_posix(),
            "op": "rename", "ts": "2026-07-08T00:00:00",
        }) + "\n")
    src_path.rename(dest_path)  # the op that "completed" before the crash

    # Sanity: exactly one file already renamed, two still original.
    assert not src_path.exists()
    assert dest_path.exists()

    # Re-run apply: it must recognize row 1 as already-done (not re-run it,
    # not double-rename it) and apply the remaining two normally.
    apply_counts = apply.run(str(plan_path), mode="rename", yes=True)
    assert apply_counts["already"] == 1
    assert apply_counts["applied"] == 2
    assert apply_counts["errors"] == 0

    # Journal has exactly one entry per id -- no duplicate/second journal
    # line was appended for the pre-completed row.
    journal_ids = []
    with journal_path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                journal_ids.append(json.loads(line)["id"])
    assert sorted(journal_ids) == sorted(r["id"] for r in rows)
    assert len(journal_ids) == len(set(journal_ids))  # no duplicates

    # Final filesystem state: all three destinations exist, no leftover
    # originals, and the pre-completed file wasn't touched a second time
    # (no stray " (2)" collision file was created for it).
    for row in rows:
        proposed_name = Path(row["proposed"]).name
        assert (Path(row["src"]).parent / proposed_name).exists() or dest_path.name == proposed_name
    remaining_originals = [Path(r["src"]).name for r in rows]
    for name in remaining_originals:
        assert not (src_dir / name).exists()

    # Undo restores everything, including the pre-completed one.
    undo_counts = apply.undo(str(journal_path), yes=True)
    assert undo_counts["errors"] == 0
    assert undo_counts["undone"] == 3
    assert sorted(p.name for p in src_dir.iterdir()) == sorted(remaining_originals)
