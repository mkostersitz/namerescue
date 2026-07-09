"""Tests for progress/logging helpers."""

from __future__ import annotations

import json
from pathlib import Path

from namerescue.core.log import Progress, setup_logging


def test_progress_unknown_total_prints_indexed_counter(capsys) -> None:
    progress = Progress(None, "scan:index", every=1, log_every=1000, unit="indexed")
    progress.tick()
    progress.tick()
    progress.tick()
    progress.done()

    stderr = capsys.readouterr().err
    assert "[scan:index]" in stderr
    assert "3 indexed" in stderr


def test_progress_periodically_writes_jsonl_log(tmp_path: Path) -> None:
    # Keep a handle so we can close handlers opened by setup_logging.
    logger = setup_logging(tmp_path)

    progress = Progress(3, "identify", every=10, log_every=2)
    progress.tick()
    progress.tick()
    progress.tick()
    progress.done()

    lines = (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()
    payloads = [json.loads(line) for line in lines]
    progress_msgs = [p["msg"] for p in payloads if p.get("type") == "progress"]

    assert "identify progress: 2/3" in progress_msgs
    assert "identify progress: 3/3" in progress_msgs

    for handler in list(logger.handlers):
        handler.close()
