"""Contract conformance test for every discovered extractor (WP-00 acceptance
#5). Auto-covers future extractors: no per-type knowledge needed here.
"""

from __future__ import annotations

from pathlib import Path

from namerescue.core.plugin import Evidence, Extractor
from namerescue.core.registry import load_extractors


def _distinct_extractors() -> list[Extractor]:
    mapping = load_extractors()
    seen: dict[int, Extractor] = {}
    for extractor in mapping.values():
        seen[id(extractor)] = extractor
    return list(seen.values())


def test_at_least_one_extractor_is_discovered() -> None:
    extractors = _distinct_extractors()
    assert len(extractors) >= 1


def test_every_extractor_declares_nonempty_types() -> None:
    for extractor in _distinct_extractors():
        assert isinstance(extractor.types, set)
        assert len(extractor.types) > 0, f"{extractor!r} declares no types"
        for type_id in extractor.types:
            assert isinstance(type_id, str)
            assert type_id


def test_every_extractor_handles_empty_file_without_raising(tmp_path: Path) -> None:
    empty = tmp_path / "empty.bin"
    empty.write_bytes(b"")

    for extractor in _distinct_extractors():
        evidence = extractor.extract(str(empty), 0)
        assert isinstance(evidence, Evidence), (
            f"{type(extractor).__name__}.extract() on an empty file "
            f"returned {evidence!r}, expected an Evidence instance"
        )
        # Sanity on the Evidence shape (contract, plugin.py).
        assert isinstance(evidence.fields, dict)
        assert isinstance(evidence.candidates, list)
        assert isinstance(evidence.damaged, bool)


def test_every_extractor_handles_missing_file_without_raising(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.bin"
    for extractor in _distinct_extractors():
        evidence = extractor.extract(str(missing), 0)
        assert isinstance(evidence, Evidence)
