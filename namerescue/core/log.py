"""Logging and progress reporting.

Structured JSON lines go to ``<work_dir>/log.jsonl``; a human-readable
stream goes to stderr. ``Progress`` prints a rate/ETA line every N files.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path


class _JsonlHandler(logging.Handler):
    """Append each record as one JSON line."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = path.open("a", encoding="utf-8", newline="\n")

    def emit(self, record: logging.LogRecord) -> None:
        payload = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key in ("record_id", "type", "stage", "unhandled"):
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = val
        try:
            self._fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self._fh.flush()
        except (OSError, ValueError):
            pass

    def close(self) -> None:
        try:
            self._fh.close()
        finally:
            super().close()


def setup_logging(work_dir: str | Path, verbose: bool = False) -> logging.Logger:
    """Configure and return the ``namerescue`` logger for a work dir."""
    logger = logging.getLogger("namerescue")
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    # Avoid duplicate handlers across re-entrant CLI calls / tests.
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()

    stderr = logging.StreamHandler(sys.stderr)
    stderr.setLevel(logging.DEBUG if verbose else logging.INFO)
    stderr.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logger.addHandler(stderr)

    logger.addHandler(_JsonlHandler(Path(work_dir) / "log.jsonl"))
    logger.propagate = False
    return logger


class Progress:
    """Emit a progress line to stderr every ``every`` items."""

    _SPINNER = ("|", "/", "-", "\\")

    def __init__(
        self,
        total: int | None,
        stage: str,
        every: int = 500,
        *,
        log_every: int = 5000,
        unit: str = "items",
    ) -> None:
        self.total = total
        self.stage = stage
        self.every = max(1, every)
        self.log_every = max(1, log_every)
        self.unit = unit
        self.n = 0
        self._start = time.monotonic()
        self._spin = 0

    def tick(self, count: int = 1) -> None:
        self.n += count
        total_known = self.total is not None
        should_render = self.n % self.every == 0 or (total_known and self.n == self.total)
        if should_render:
            self._render_progress()
        if self.n % self.log_every == 0:
            self._emit_log_progress()

    def done(self) -> None:
        if self.n % self.every != 0:
            self._render_progress()
        if self.n % self.log_every != 0:
            self._emit_log_progress()
        sys.stderr.write("\n")
        sys.stderr.flush()

    def _render_progress(self) -> None:
        elapsed = max(1e-6, time.monotonic() - self._start)
        rate = self.n / elapsed
        spinner = self._SPINNER[self._spin % len(self._SPINNER)]
        self._spin += 1
        if self.total is None:
            msg = f"\r[{self.stage}] {spinner} {self.n} {self.unit} ({rate:.0f}/s)"
        else:
            remaining = (self.total - self.n) / rate if rate > 0 else 0
            msg = (
                f"\r[{self.stage}] {spinner} {self.n}/{self.total} "
                f"({rate:.0f}/s, ETA {remaining:.0f}s)"
            )
        sys.stderr.write(msg)
        sys.stderr.flush()

    def _emit_log_progress(self) -> None:
        logging.getLogger("namerescue").info(
            f"{self.stage} progress: {self.n}"
            if self.total is None
            else f"{self.stage} progress: {self.n}/{self.total}",
            extra={"stage": self.stage, "type": "progress"},
        )
