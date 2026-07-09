"""Regression tests for two WP-00 fixes found during integration.

1. ``identify._looks_text`` must not classify NUL-free random binary as text.
2. ``propose`` must not recompute proposals for records already applied
   (which would use a now-stale ``src`` path after a rename-mode apply).
"""

from __future__ import annotations

import random

from namerescue.core import identify, inventory, propose, scan
from namerescue.core.inventory import Record


def test_nul_free_random_binary_is_unknown(tmp_path):
    """A binary blob with no NUL in the first 4 KB stays 'unknown'."""
    rnd = random.Random(1234)
    data = bytes(rnd.randint(1, 255) for _ in range(3000))
    assert b"\x00" not in data
    p = tmp_path / "recovered_binary.dat"
    p.write_bytes(data)
    type_id, _ = identify.detect(p)
    assert type_id == "unknown"


def test_latin1_text_still_detected(tmp_path):
    """High-bit non-UTF-8 text (cp1252/latin-1) must still read as text."""
    p = tmp_path / "note"
    p.write_bytes("Café résumé, déjà vu, naïve fiancée, more words here\n".encode("latin-1"))
    type_id, _ = identify.detect(p)
    assert type_id in {"txt", "csv", "md", "html", "xml", "json"}


def test_propose_skips_applied_records(tmp_path):
    """Re-running propose after apply must not touch applied records."""
    inv = tmp_path / "inventory.jsonl"
    # One already-applied record whose src no longer exists on disk (renamed).
    applied = Record(
        id="aaaa0001",
        src=(tmp_path / "OLD_RANDOM_NAME.bin").as_posix(),
        size=10,
        mtime="2020-01-01T00:00:00",
        sha256="a" * 64,
        type="txt",
        ext=".txt",
        candidates=[{"name": "Meeting notes", "confidence": 0.4, "source": "txt-first-line"}],
        proposed="Meeting notes.txt",
        status=inventory.STATUS_APPLIED,
    )
    # One fresh analyzed record that SHOULD get a proposal.
    fresh = Record(
        id="bbbb0002",
        src=(tmp_path / "recovered_0002").as_posix(),
        size=10,
        mtime="2020-01-01T00:00:00",
        sha256="b" * 64,
        type="txt",
        ext=".txt",
        candidates=[{"name": "Shopping list here", "confidence": 0.4, "source": "txt-first-line"}],
        status=inventory.STATUS_ANALYZED,
    )
    inventory.write_records(inv, [applied, fresh])

    propose.run(str(tmp_path))

    records = {r.id: r for r in inventory.read_records(inv)}
    # Applied record untouched: still applied, proposal unchanged.
    assert records["aaaa0001"].status == inventory.STATUS_APPLIED
    assert records["aaaa0001"].proposed == "Meeting notes.txt"
    # Fresh record proposed normally.
    assert records["bbbb0002"].status == inventory.STATUS_PROPOSED
    assert records["bbbb0002"].proposed == "Shopping list here.txt"


def test_scan_continues_when_hashing_one_file_fails(tmp_path, monkeypatch):
    """A single unreadable file during scan must not abort the whole run."""
    src = tmp_path / "src"
    work = tmp_path / "work"
    src.mkdir()

    bad = src / "bad.bin"
    ok = src / "ok.bin"
    bad.write_bytes(b"bad")
    ok.write_bytes(b"ok")

    real_hash_file = scan.hash_file

    def flaky_hash(path):
        if path == bad:
            raise OSError("permission denied")
        return real_hash_file(path)

    monkeypatch.setattr(scan, "hash_file", flaky_hash)

    added = scan.run(str(src), str(work))
    assert added == 1

    records = inventory.read_records(work / "inventory.jsonl")
    sources = [r.src for r in records]
    assert sources == [ok.as_posix()]
    assert bad.as_posix() not in sources
