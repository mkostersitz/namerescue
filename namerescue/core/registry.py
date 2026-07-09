"""Extractor auto-discovery.

Imports every non-underscore module in ``namerescue.extractors`` and reads
its module-level ``EXTRACTOR`` instance, building a ``type -> extractor``
map. A missing or malformed module is logged and skipped, never fatal.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil

from .. import extractors as _ext_pkg
from .plugin import Extractor

_log = logging.getLogger("namerescue")


def load_extractors() -> dict[str, Extractor]:
    """Return a mapping of canonical type id -> extractor instance."""
    mapping: dict[str, Extractor] = {}
    for mod in pkgutil.iter_modules(_ext_pkg.__path__):
        if mod.name.startswith("_"):
            continue
        full = f"namerescue.extractors.{mod.name}"
        try:
            module = importlib.import_module(full)
        except Exception as exc:  # noqa: BLE001 - a broken plugin must not crash the run
            _log.warning("failed to import extractor %s: %s", full, exc)
            continue
        extractor = getattr(module, "EXTRACTOR", None)
        if not isinstance(extractor, Extractor):
            _log.warning("module %s has no valid EXTRACTOR", full)
            continue
        for type_id in extractor.types:
            if type_id in mapping:
                _log.warning(
                    "type %s claimed by multiple extractors (%s wins)",
                    type_id,
                    full,
                )
            mapping[type_id] = extractor
    return mapping
