"""WP-11 performance smoke tests (SPEC sec. 7 / sec. 9.4).

Marked ``slow`` so the default ``pytest -m "not slow"`` run (required to
stay under 60s, per the WP-11 acceptance criteria) never executes these.
Run explicitly with ``pytest tests/e2e -q -m slow``.

Two checks:

1. A 2000-5000 tiny-file generated corpus through the full pipeline
   (scan -> identify -> analyze -> propose) completes well inside a
   generous 180s budget (SPEC targets 3 min for a much larger/richer real
   corpus; this is a scaled-down, tiny-file stand-in for a shared dev box).
2. A synthetic inventory of candidate records exercises ``propose.run``
   alone. SPEC 9.4 targets < 60s for 100k records; this uses 20k (scaled
   down 5x for CI speed) and asserts a proportionally scaled budget.
"""

from __future__ import annotations

import random
import time
from pathlib import Path

import pytest

from namerescue.core import analyze, identify, inventory, propose, scan
from tests.corpus.generate_corpus import generate_tiny

pytestmark = pytest.mark.slow

_TINY_FILE_COUNT = 3000
_TINY_PIPELINE_BUDGET_S = 180.0

_SYNTHETIC_RECORD_COUNT = 20_000
# SPEC 9.4 targets 100k records < 60s; this corpus is scaled down 5x for
# CI speed, so the proportional budget is 60/5 = 12s. Generous margin
# (observed ~4s locally) accounts for a slower/shared dev machine.
_PROPOSE_BUDGET_S = 30.0


def test_full_pipeline_on_tiny_file_corpus(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    work_dir = tmp_path / "work"
    generate_tiny(src_dir, _TINY_FILE_COUNT, seed=0)

    start = time.perf_counter()
    scan.run(str(src_dir), str(work_dir))
    identify.run(str(work_dir))
    analyzed, errors = analyze.run(str(work_dir))
    propose.run(str(work_dir))
    elapsed = time.perf_counter() - start

    records = inventory.read_records(work_dir / "inventory.jsonl")
    assert len(records) == _TINY_FILE_COUNT
    assert errors == 0
    assert elapsed < _TINY_PIPELINE_BUDGET_S, (
        f"full pipeline over {_TINY_FILE_COUNT} tiny files took {elapsed:.1f}s, "
        f"budget is {_TINY_PIPELINE_BUDGET_S}s"
    )


def _make_synthetic_inventory(n: int, seed: int = 0) -> list[inventory.Record]:
    rng = random.Random(seed)
    records: list[inventory.Record] = []
    for i in range(n):
        roll = rng.random()
        if roll < 0.3:
            candidates = [{"name": f"Document {i} Title", "confidence": 0.9, "source": "synthetic-high"}]
            type_id = "docx"
        elif roll < 0.6:
            candidates = [{"name": f"first line of file {i}", "confidence": 0.4, "source": "synthetic-low"}]
            type_id = "txt"
        else:
            candidates = []
            type_id = "unknown"
        records.append(
            inventory.Record(
                id=f"{i:08x}"[:8],
                src=f"C:/synthetic/restore/f{i:06d}.bin",
                size=1000 + i,
                mtime="2020-01-01T00:00:00",
                sha256=f"{i:064x}",
                type=type_id,
                mime="",
                ext=".bin",
                id_confidence=0.5,
                evidence={},
                candidates=candidates,
                damaged=False,
                error=None,
                proposed=None,
                duplicate_of=None,
                status=inventory.STATUS_ANALYZED,
            )
        )
    return records


def test_propose_on_synthetic_20k_inventory(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    records = _make_synthetic_inventory(_SYNTHETIC_RECORD_COUNT)
    inventory.write_records(work_dir / "inventory.jsonl", records)

    start = time.perf_counter()
    counts = propose.run(str(work_dir))
    elapsed = time.perf_counter() - start

    assert counts["proposed"] == _SYNTHETIC_RECORD_COUNT
    assert elapsed < _PROPOSE_BUDGET_S, (
        f"propose over {_SYNTHETIC_RECORD_COUNT} records took {elapsed:.1f}s, "
        f"budget is {_PROPOSE_BUDGET_S}s"
    )
