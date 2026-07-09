"""Configuration loading: shipped defaults overlaid with an optional
per-work-dir ``config.toml``.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

# Repo root holds config.default.toml: core/config.py -> parents[2].
_DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config.default.toml"

# Hard-coded fallback if config.default.toml is missing (keeps the tool
# runnable from a partial checkout).
_BUILTIN: dict[str, Any] = {
    "analyze": {"timeout_seconds": 30},
    "templates": {
        "mp3": "{artist} - {album} - {track:02d} - {title}",
        "flac": "{artist} - {album} - {track:02d} - {title}",
        "m4a": "{artist} - {title}",
        "ogg": "{artist} - {title}",
        "wma": "{artist} - {title}",
    },
}


def _deep_merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, val in over.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], val)
        else:
            out[key] = val
    return out


def load_config(work_dir: str | Path | None = None) -> dict[str, Any]:
    """Return the merged configuration.

    Order of precedence (later wins): builtin defaults, config.default.toml,
    ``<work_dir>/config.toml``.
    """
    cfg = dict(_BUILTIN)
    if _DEFAULT_PATH.exists():
        with _DEFAULT_PATH.open("rb") as fh:
            cfg = _deep_merge(cfg, tomllib.load(fh))
    if work_dir is not None:
        user = Path(work_dir) / "config.toml"
        if user.exists():
            with user.open("rb") as fh:
                cfg = _deep_merge(cfg, tomllib.load(fh))
    return cfg
