"""The extractor plugin contract. FROZEN as of WP-00.

Any change to the interfaces in this module invalidates every extractor
work package and must be coordinated across all of them. Extractors MUST:

1. Open source files read-only; never modify content or mtime.
2. Never raise out of ``extract()``. Corrupt input is the normal case.
   Salvage what you can and set ``Evidence.damaged = True``; on total
   failure return an empty ``Evidence``.
3. Bound memory (document read caps) and time (no network, no quadratic
   parsing of hostile input). The core additionally wraps each call in a
   timeout, but do not rely on it.
4. Emit at least one ``NameCandidate`` whenever anything usable was found.
5. Return raw candidate stems: NO extension, NO filesystem sanitization
   (the core owns that).
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Confidence bands (uniform across all extractors), see SPEC 4.5.
BAND_HIGH = 0.85  # explicit authored metadata (ID3 title, OOXML core title, EXIF)
BAND_MEDIUM = 0.5  # derived from content structure (first heading, email subject)
BAND_LOW = 0.15  # weak content heuristics (first text line, dominant words)


@dataclass
class NameCandidate:
    """A proposed filename stem with confidence and provenance.

    ``name`` is a raw stem: no extension, not yet sanitized for the
    filesystem. ``confidence`` is in [0.0, 1.0] (see the BAND_* constants).
    ``source`` is machine-readable provenance, e.g. ``"id3-artist-title"``.
    """

    name: str
    confidence: float
    source: str


@dataclass
class Evidence:
    """Everything an extractor salvaged from one file.

    ``fields`` holds raw extracted metadata (used by proposer templates).
    ``candidates`` is the ranked list of naming options. ``damaged`` is set
    when data was recovered despite corruption.
    """

    fields: dict[str, str] = field(default_factory=dict)
    candidates: list[NameCandidate] = field(default_factory=list)
    damaged: bool = False


class Extractor:
    """Base class for every file-type extractor.

    Subclasses set ``types`` (the canonical type ids they handle) and
    implement ``extract``.
    """

    types: set[str] = set()

    def extract(self, path: str, size: int) -> Evidence:
        raise NotImplementedError
