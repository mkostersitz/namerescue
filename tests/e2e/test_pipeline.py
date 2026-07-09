"""WP-11 end-to-end tests: full pipeline over a generated clean corpus.

Covers SPEC acceptance criteria 1-3 (SPEC.md sec. 9) and the WP-11 brief's
full-run / immutability / apply-undo / duplicate / collision requirements.
Everything here is unconditional (never skipped): all nine extractor
packages are merged, so every type in the generated corpus has a real
extractor behind it.
"""

from __future__ import annotations

import collections
import hashlib
from pathlib import Path

import pytest

from namerescue.core import analyze, apply, identify, inventory, propose, scan
from tests.corpus.generate_corpus import TruthRecord, generate
from tests.extractors._ooxml_fixtures import make_docx

_BAND_THRESHOLD = {"high": 0.85, "medium": 0.5, "low": 0.15}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tree_hashes(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): _sha256(p) for p in root.rglob("*") if p.is_file()}


def _tree_mtimes(root: Path) -> dict[str, float]:
    return {p.relative_to(root).as_posix(): p.stat().st_mtime for p in root.rglob("*") if p.is_file()}


def _duplicate_relpaths(records: list[inventory.Record], src_root: Path) -> set[str]:
    groups: dict[str, list[inventory.Record]] = collections.defaultdict(list)
    for r in records:
        groups[r.sha256].append(r)
    dup: set[str] = set()
    for recs in groups.values():
        if len(recs) > 1:
            for r in recs:
                dup.add(Path(r.src).relative_to(src_root).as_posix())
    return dup


def _run_full_pipeline(src_dir: Path, work_dir: Path) -> None:
    scan.run(str(src_dir), str(work_dir))
    identify.run(str(work_dir))
    analyze.run(str(work_dir))
    propose.run(str(work_dir))


@pytest.fixture
def clean_corpus(tmp_path: Path) -> tuple[Path, list[TruthRecord]]:
    src_dir = tmp_path / "src"
    truth = generate(src_dir, seed=0, damage=False)
    return src_dir, truth


# --------------------------------------------------------------------------
# Full-run test: type accuracy, band, stem vs. truth.jsonl
# --------------------------------------------------------------------------


def test_full_run_matches_truth(clean_corpus: tuple[Path, list[TruthRecord]], tmp_path: Path) -> None:
    src_dir, truth = clean_corpus
    work_dir = tmp_path / "work"

    _run_full_pipeline(src_dir, work_dir)

    records = inventory.read_records(work_dir / "inventory.jsonl")
    assert len(records) == len(truth)
    by_relpath = {Path(r.src).relative_to(src_dir).as_posix(): r for r in records}
    dup_relpaths = _duplicate_relpaths(records, src_dir)

    type_mismatches = []
    band_mismatches = []
    stem_mismatches = []

    for t in truth:
        rec = by_relpath[t.path]
        if rec.type != t.true_type:
            type_mismatches.append((t.path, t.true_type, rec.type))

        if t.path in dup_relpaths:
            # Duplicate handling is asserted separately below; only one
            # member of the pair gets a real proposal.
            continue

        if t.expected_band == "floor":
            if rec.candidates:
                band_mismatches.append((t.path, "floor", rec.candidates))
        else:
            best = max((c["confidence"] for c in rec.candidates), default=None)
            threshold = _BAND_THRESHOLD[t.expected_band]
            if best is None or best < threshold:
                band_mismatches.append((t.path, t.expected_band, best))

        proposed = (rec.proposed or "").lower()
        if t.expected_stem_contains not in proposed:
            stem_mismatches.append((t.path, t.expected_stem_contains, rec.proposed))

    assert not type_mismatches, f"type mismatches: {type_mismatches}"
    assert not band_mismatches, f"band mismatches: {band_mismatches}"
    assert not stem_mismatches, f"stem mismatches: {stem_mismatches}"


# --------------------------------------------------------------------------
# Immutability: sha256 + mtime unchanged across the ENTIRE pipeline,
# including apply --mode copy and undo (SPEC acceptance #2).
# --------------------------------------------------------------------------


def test_immutability_across_full_pipeline(
    clean_corpus: tuple[Path, list[TruthRecord]], tmp_path: Path
) -> None:
    src_dir, _truth = clean_corpus
    work_dir = tmp_path / "work"
    dest_dir = tmp_path / "copies"

    hashes_before = _tree_hashes(src_dir)
    mtimes_before = _tree_mtimes(src_dir)

    _run_full_pipeline(src_dir, work_dir)

    plan_path = work_dir / "plan.csv"
    apply_counts = apply.run(str(plan_path), mode="copy", dest=str(dest_dir), yes=True)
    assert apply_counts["errors"] == 0

    undo_counts = apply.undo(str(work_dir / "journal.jsonl"), yes=True)
    assert undo_counts["errors"] == 0

    hashes_after = _tree_hashes(src_dir)
    mtimes_after = _tree_mtimes(src_dir)

    assert hashes_after == hashes_before
    assert mtimes_after == mtimes_before


# --------------------------------------------------------------------------
# Apply/undo round-trip in RENAME mode on a disposable copy of the tree.
# --------------------------------------------------------------------------


def test_apply_undo_round_trip_rename_mode(
    clean_corpus: tuple[Path, list[TruthRecord]], tmp_path: Path
) -> None:
    src_dir, _truth = clean_corpus
    work_dir = tmp_path / "work"

    hashes_before = _tree_hashes(src_dir)
    names_before = sorted(p.relative_to(src_dir).as_posix() for p in src_dir.rglob("*") if p.is_file())

    _run_full_pipeline(src_dir, work_dir)

    records = inventory.read_records(work_dir / "inventory.jsonl")
    proposed_count = sum(1 for r in records if r.status == inventory.STATUS_PROPOSED)

    apply_counts = apply.run(str(work_dir / "plan.csv"), mode="rename", yes=True)
    assert apply_counts["errors"] == 0
    assert apply_counts["applied"] == proposed_count

    names_after_apply = sorted(
        p.relative_to(src_dir).as_posix() for p in src_dir.rglob("*") if p.is_file()
    )
    assert names_after_apply != names_before  # something actually got renamed

    undo_counts = apply.undo(str(work_dir / "journal.jsonl"), yes=True)
    assert undo_counts["errors"] == 0
    assert undo_counts["undone"] == apply_counts["applied"]

    names_after_undo = sorted(
        p.relative_to(src_dir).as_posix() for p in src_dir.rglob("*") if p.is_file()
    )
    hashes_after_undo = _tree_hashes(src_dir)

    assert names_after_undo == names_before
    assert hashes_after_undo == hashes_before


# --------------------------------------------------------------------------
# Duplicate handling: each pair -> exactly one proposed rename, the other
# has duplicate_of set and status skipped.
# --------------------------------------------------------------------------


def test_duplicate_handling(clean_corpus: tuple[Path, list[TruthRecord]], tmp_path: Path) -> None:
    src_dir, truth = clean_corpus
    work_dir = tmp_path / "work"

    _run_full_pipeline(src_dir, work_dir)

    records = inventory.read_records(work_dir / "inventory.jsonl")
    groups: dict[str, list[inventory.Record]] = collections.defaultdict(list)
    for r in records:
        groups[r.sha256].append(r)

    dup_groups = [recs for recs in groups.values() if len(recs) > 1]
    # The generated clean corpus deliberately contains exactly two duplicate
    # pairs (see generate_corpus._clean_item_specs).
    assert len(dup_groups) == 2
    for recs in dup_groups:
        assert len(recs) == 2
        statuses = sorted(r.status for r in recs)
        assert statuses == [inventory.STATUS_PROPOSED, inventory.STATUS_SKIPPED]
        skipped = [r for r in recs if r.status == inventory.STATUS_SKIPPED][0]
        proposed = [r for r in recs if r.status == inventory.STATUS_PROPOSED][0]
        assert skipped.duplicate_of == proposed.id
        assert skipped.proposed is None
        assert proposed.proposed


# --------------------------------------------------------------------------
# Collision handling: two distinct-content files whose evidence forces the
# exact same proposed stem -> " (2)" suffix, no overwrite.
# --------------------------------------------------------------------------


def test_collision_gets_numeric_suffix(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    work_dir = tmp_path / "work"
    src_dir.mkdir()

    # Same directory, same authored title, different body -> different
    # sha256 (not a duplicate) but the same sanitized proposed stem.
    make_docx(src_dir / "FILE0001.CHK", title="Collision Test", paragraph="First body variant.")
    make_docx(src_dir / "FILE0002.CHK", title="Collision Test", paragraph="Second body variant, longer.")

    scan.run(str(src_dir), str(work_dir))
    identify.run(str(work_dir))
    analyze.run(str(work_dir))
    propose.run(str(work_dir))

    records = inventory.read_records(work_dir / "inventory.jsonl")
    assert len(records) == 2
    assert records[0].sha256 != records[1].sha256  # genuinely distinct content
    proposed_names = sorted(r.proposed for r in records)
    assert all(n is not None for n in proposed_names)
    stems = [Path(n).stem.lower() for n in proposed_names]
    assert any(s.endswith("(2)") for s in stems), f"expected a numeric-suffix collision, got {stems}"
    # No overwrite: both files still exist on disk, one is unrenamed source.
    assert len({r.src for r in records}) == 2
