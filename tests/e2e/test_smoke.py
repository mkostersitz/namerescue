"""End-to-end smoke test over ``build_mixed_tree`` (WP-00 acceptance #1,
SPEC acceptance #1/#2/#3).

Runs the full pipeline (scan -> identify -> analyze -> propose -> apply
copy -> undo) over a small mixed corpus and checks: type detection matches
ground truth, every non-duplicate file gets a proposed name, the duplicate
pair is correctly flagged, analyze reports zero errors on this clean tree,
and source files are never modified across the entire run.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from namerescue.core import analyze, apply, identify, inventory, propose, scan
from tests.fixtures.make_fixtures import build_mixed_tree


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_full_pipeline_smoke(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    work_dir = tmp_path / "work"
    dest_dir = tmp_path / "copies"

    ground_truth = build_mixed_tree(src_dir, seed=0)
    assert 10 <= len(ground_truth) <= 15

    hashes_before = {p.name: _sha256(p) for p, _ in ground_truth}

    # -- scan --
    added = scan.run(str(src_dir), str(work_dir))
    assert added == len(ground_truth)

    # -- identify --
    identify.run(str(work_dir))
    records = inventory.read_records(work_dir / "inventory.jsonl")
    by_name = {Path(r.src).name: r for r in records}

    for path, expected_type in ground_truth:
        got = by_name[path.name]
        assert got.type == expected_type, f"{path.name}: expected {expected_type}, got {got.type}"

    # -- analyze: clean tree -> zero errors --
    analyzed, errors = analyze.run(str(work_dir))
    assert errors == 0
    assert analyzed == len(ground_truth)

    # -- propose --
    counts = propose.run(str(work_dir))
    records = inventory.read_records(work_dir / "inventory.jsonl")
    by_name = {Path(r.src).name: r for r in records}

    # Exactly one duplicate pair (2 files, same content) -> exactly one is
    # skipped with duplicate_of set; the other proposes normally.
    dup_pair = [name for name, r in by_name.items()
                if name in ("FILE0010.CHK", "recovered_0011.tmp")]
    assert len(dup_pair) == 2
    statuses = sorted(by_name[n].status for n in dup_pair)
    assert statuses == [inventory.STATUS_PROPOSED, inventory.STATUS_SKIPPED]
    skipped = [n for n in dup_pair if by_name[n].status == inventory.STATUS_SKIPPED][0]
    assert by_name[skipped].duplicate_of is not None
    assert by_name[skipped].proposed is None

    assert counts["duplicates"] == 1

    # Every non-duplicate (non-skipped) record has a proposed name (floor
    # name is acceptable -- it just must not be None/empty).
    non_skipped = [r for r in records if r.status != inventory.STATUS_SKIPPED]
    assert len(non_skipped) == len(ground_truth) - 1
    for r in non_skipped:
        assert r.proposed, f"record {r.id} ({r.src}) has no proposed name"

    # -- apply (copy mode) + undo: exercises WP-00 AC#1's full chain --
    plan_path = work_dir / "plan.csv"
    apply_counts = apply.run(str(plan_path), mode="copy", dest=str(dest_dir), yes=True)
    assert apply_counts["errors"] == 0
    assert apply_counts["applied"] == len(non_skipped)

    undo_counts = apply.undo(str(work_dir / "journal.jsonl"), yes=True)
    assert undo_counts["errors"] == 0
    assert undo_counts["undone"] == apply_counts["applied"]

    # -- source immutability across the WHOLE run --
    hashes_after = {p.name: _sha256(p) for p, _ in ground_truth}
    assert hashes_after == hashes_before
    names_after = sorted(p.name for p in src_dir.iterdir())
    names_before = sorted(p.name for p, _ in ground_truth)
    assert names_after == names_before


def test_pipeline_is_resumable_and_idempotent(tmp_path: Path) -> None:
    """Re-running scan/identify/analyze/propose without --force should be a
    safe no-op on already-processed records (SPEC 4: "resumable")."""
    src_dir = tmp_path / "src"
    work_dir = tmp_path / "work"
    build_mixed_tree(src_dir, seed=1)

    scan.run(str(src_dir), str(work_dir))
    identify.run(str(work_dir))
    analyze.run(str(work_dir))
    propose.run(str(work_dir))
    first_pass = inventory.read_records(work_dir / "inventory.jsonl")

    # Re-run everything again: scan finds no new files, and nothing crashes.
    added_again = scan.run(str(src_dir), str(work_dir))
    assert added_again == 0
    identify.run(str(work_dir))
    analyze.run(str(work_dir))
    propose.run(str(work_dir))
    second_pass = inventory.read_records(work_dir / "inventory.jsonl")

    # Keyed by src (not id): duplicate-content records intentionally share
    # the same id (first 8 hex of sha256), so id is not unique per record.
    first_by_src = {r.src: r.to_dict() for r in first_pass}
    second_by_src = {r.src: r.to_dict() for r in second_pass}
    assert first_by_src == second_by_src
