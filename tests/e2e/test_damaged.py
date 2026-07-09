"""WP-11 end-to-end tests over the damaged/decoy corpus.

Covers SPEC acceptance criterion 5 (corrupt-corpus run finishes cleanly,
no unhandled tracebacks) and the WP-11 brief's no-crash / salvage-floor /
truncation-matrix requirements. These are deliberately looser than
``test_pipeline.py``: damage is expected to degrade type detection and
confidence, sometimes unpredictably (see docs/wp11-findings.md for the
observed docx/zip reclassification-under-truncation behavior) -- what must
hold unconditionally is that nothing crashes and every record reaches a
terminal, explained state.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from namerescue.core import analyze, identify, inventory, propose, scan
from tests.corpus.generate_corpus import generate
from tests.extractors._audio_fixtures import make_mp3_with_id3v2, make_truncated_mp3
from tests.extractors._image_fixtures import make_jpeg_exif_datetime_model, make_truncated
from tests.extractors._ooxml_fixtures import make_docx, truncated_copy
from tests.extractors._pdf_fixtures import make_truncated_pdf

_TERMINAL_STATUSES = {
    inventory.STATUS_PROPOSED,
    inventory.STATUS_SKIPPED,
    inventory.STATUS_APPLIED,
    inventory.STATUS_ERROR,
}


def _run_full_pipeline(src_dir: Path, work_dir: Path) -> tuple[int, int]:
    scan.run(str(src_dir), str(work_dir))
    identify.run(str(work_dir))
    return analyze.run(str(work_dir))


@pytest.fixture
def damaged_corpus(tmp_path: Path):
    src_dir = tmp_path / "src"
    truth = generate(src_dir, seed=0, damage=True)
    return src_dir, truth


# --------------------------------------------------------------------------
# No-crash guarantee
# --------------------------------------------------------------------------


def test_no_crash_over_damaged_corpus(damaged_corpus, tmp_path: Path) -> None:
    src_dir, truth = damaged_corpus
    work_dir = tmp_path / "work"

    analyzed, errors = _run_full_pipeline(src_dir, work_dir)
    propose.run(str(work_dir))

    records = inventory.read_records(work_dir / "inventory.jsonl")
    assert len(records) == len(truth)

    # Every record reached a terminal status -- nothing left "stuck" at
    # scanned/identified, which would indicate an unhandled abort mid-run.
    stuck = [r for r in records if r.status not in _TERMINAL_STATUSES]
    assert not stuck, f"records never reached a terminal status: {[r.id for r in stuck]}"

    # analyze() is contractually never supposed to error (every extractor
    # must catch its own exceptions) -- a handful of explained errors would
    # still be "no crash", but on this corpus we expect exactly zero.
    assert errors == 0, f"analyze reported {errors} unexpected extractor errors"
    error_records = [r for r in records if r.status == inventory.STATUS_ERROR]
    assert not error_records, f"records left in error status: {[r.id for r in error_records]}"


# --------------------------------------------------------------------------
# Salvage floor: every damaged-but-headed file still gets *some* proposal;
# decoys/cross-glued/empty land on "unknown" with no forced real candidate.
# --------------------------------------------------------------------------


def test_salvage_floor_for_damaged_and_decoy_files(damaged_corpus, tmp_path: Path) -> None:
    src_dir, truth = damaged_corpus
    work_dir = tmp_path / "work"

    _run_full_pipeline(src_dir, work_dir)
    propose.run(str(work_dir))

    records = inventory.read_records(work_dir / "inventory.jsonl")
    by_relpath = {Path(r.src).relative_to(src_dir).as_posix(): r for r in records}

    damage_records = [t for t in truth if t.path.startswith("damaged/")]
    assert damage_records, "generator did not emit any damage variants"

    for t in damage_records:
        rec = by_relpath[t.path]
        # Skipped-as-duplicate is also an acceptable terminal outcome (a
        # zeroed/truncated copy can coincidentally collide in content with
        # another record); everything else must carry a proposed name.
        if rec.status == inventory.STATUS_SKIPPED:
            continue
        assert rec.proposed, f"{t.path} (type={rec.type}) never got a proposal at all"

        is_decoy_like = t.true_type == "unknown"
        if is_decoy_like:
            # Decoys / cross-glued / empty: no extractor runs (unknown has
            # none), so candidates must be empty and the name must be the
            # core-generated floor name, not a fabricated real candidate.
            assert rec.candidates == [], f"{t.path} unexpectedly produced candidates: {rec.candidates}"


# --------------------------------------------------------------------------
# Truncation matrix: 90/60/30/10% for docx, mp3, jpg, pdf -> no crash ever.
# --------------------------------------------------------------------------

_FRACTIONS = [0.9, 0.6, 0.3, 0.1]


@pytest.mark.parametrize("fraction", _FRACTIONS)
def test_docx_truncation_matrix_no_crash(tmp_path: Path, fraction: float) -> None:
    src_dir = tmp_path / "src"
    work_dir = tmp_path / "work"
    full = make_docx(
        src_dir / "_full.docx",
        title="Truncation Matrix Test",
        paragraph="Body content for the truncation matrix test scenario here.",
    )
    truncated_copy(full, src_dir / "FILE9999.CHK", keep_fraction=fraction)
    full.unlink()

    analyzed, errors = _run_full_pipeline(src_dir, work_dir)
    propose.run(str(work_dir))

    records = inventory.read_records(work_dir / "inventory.jsonl")
    assert len(records) == 1
    assert errors == 0
    assert records[0].status in _TERMINAL_STATUSES


@pytest.mark.parametrize("fraction", _FRACTIONS)
def test_mp3_truncation_matrix_no_crash(tmp_path: Path, fraction: float) -> None:
    src_dir = tmp_path / "src"
    work_dir = tmp_path / "work"
    full = make_mp3_with_id3v2(
        src_dir / "_full.mp3", artist="Truncation Testers", album="Matrix", title="Cutoff", track="1"
    )
    make_truncated_mp3(src_dir / "recovered_7777", full, keep_fraction=fraction)
    full.unlink()

    analyzed, errors = _run_full_pipeline(src_dir, work_dir)
    propose.run(str(work_dir))

    records = inventory.read_records(work_dir / "inventory.jsonl")
    assert len(records) == 1
    assert errors == 0
    assert records[0].status in _TERMINAL_STATUSES


@pytest.mark.parametrize("fraction", _FRACTIONS)
def test_jpg_truncation_matrix_no_crash(tmp_path: Path, fraction: float) -> None:
    src_dir = tmp_path / "src"
    work_dir = tmp_path / "work"
    full = make_jpeg_exif_datetime_model(src_dir / "_full.jpg")
    make_truncated(src_dir / "f7A2C1D.dat", full, fraction)
    full.unlink()

    analyzed, errors = _run_full_pipeline(src_dir, work_dir)
    propose.run(str(work_dir))

    records = inventory.read_records(work_dir / "inventory.jsonl")
    assert len(records) == 1
    assert errors == 0
    assert records[0].status in _TERMINAL_STATUSES


@pytest.mark.parametrize("fraction", _FRACTIONS)
def test_pdf_truncation_matrix_no_crash(tmp_path: Path, fraction: float) -> None:
    src_dir = tmp_path / "src"
    work_dir = tmp_path / "work"
    make_truncated_pdf(
        src_dir / "RECOVERY0001.OLD",
        title="Truncation Matrix PDF",
        creation_date="D:20200101120000",
        keep_fraction=fraction,
    )

    analyzed, errors = _run_full_pipeline(src_dir, work_dir)
    propose.run(str(work_dir))

    records = inventory.read_records(work_dir / "inventory.jsonl")
    assert len(records) == 1
    assert errors == 0
    assert records[0].status in _TERMINAL_STATUSES
