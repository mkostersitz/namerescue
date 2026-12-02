"""Deterministic integration-corpus generator for NameRescue's E2E tests
(WP-11).

CLI:

    python -m tests.corpus.generate_corpus <DEST> [--seed N] [--damage]

Builds a tree of *real, valid* files under ``<DEST>`` by reusing the
fixture builders already delivered by WP-00 (``tests/fixtures/make_fixtures``)
and by each extractor work package's own private fixture module
(``tests/extractors/_<name>_fixtures.py``) -- nothing here reinvents fixture
construction. Files get random names and wrong/missing extensions, the way
a disk-recovery tool actually produces them. Ground truth is written to
``<DEST>/../truth.jsonl``: one JSON object per file with
``{"path", "true_type", "expected_stem_contains", "expected_band"}``.

Determinism: every byte written is either fixed content or driven by
``random.Random(seed)`` -- no wall-clock or network dependence. The same
seed always produces the same file tree and the same truth.jsonl (mtimes
aside, which the filesystem controls and which SPEC/AC does not require to
be reproducible).
"""

from __future__ import annotations

import argparse
import io
import json
import random
import string
import sys
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from tests.extractors._archive_fixtures import (
    make_7z_flat_members,
    make_7z_single_root,
    make_rar4_wellformed,
    make_zip_single_root,
    make_zip_with_comment,
)
from tests.extractors._audio_fixtures import (
    make_flac_with_tags,
    make_mp3_with_id3v2,
    make_wav,
)
from tests.extractors._email_fixtures import build_msg_bytes, make_eml
from tests.extractors._image_fixtures import (
    make_bmp_plain,
    make_gif_plain,
    make_jpeg_exif_datetime_model,
    make_png_with_title,
)
from tests.extractors._legacy_office_fixtures import (
    make_ole_doc_with_title,
    make_ole_ppt_with_text,
    make_ole_xls_with_sheets,
    make_rtf_with_title,
)
from tests.extractors._ooxml_fixtures import make_docx, make_pptx, make_xlsx
from tests.extractors._pdf_fixtures import (
    make_pdf_with_first_page_text,
    make_pdf_with_metadata,
)
from tests.extractors._text_fixtures import (
    make_csv,
    make_html,
    make_json_object,
    make_md_heading,
    make_xml,
)
from tests.extractors._video_fixtures import (
    make_avi_with_info,
    make_mkv_with_title,
    make_mp4_with_title,
    make_wmv_with_title,
)
from tests.fixtures.make_fixtures import make_random_bytes as _shared_random_bytes

Builder = Callable[[Path], None]

_WRONG_EXTS = [
    ".CHK", ".DAT", ".TMP", ".BIN", ".OLD", ".REC", ".dll", ".sys", ".bak", ".~", ".000",
]
_SUBDIRS = ["", "restore", "restore/DCIM", "lost+found", "recovered/batch2"]


@dataclass
class TruthRecord:
    path: str
    true_type: str
    expected_stem_contains: str
    expected_band: str


# --------------------------------------------------------------------------
# Random (but deterministic) naming
# --------------------------------------------------------------------------


def _random_name(rng: random.Random, used: set[str]) -> str:
    """A misleading recovered-disk-style filename, unique within ``used``."""
    for _ in range(1000):
        n = rng.randint(0, 99999)
        letters = "".join(rng.choice(string.ascii_uppercase + string.digits) for _ in range(6))
        ext = rng.choice(_WRONG_EXTS)
        style = rng.choice(
            [
                f"FILE{n:04d}{ext}",
                f"recovered_{n:04d}",
                f"f{letters}{ext.lower()}",
                f"RECOVERY{n:05d}{ext}",
                f"~{letters}",
            ]
        )
        key = style.lower()
        if key not in used:
            used.add(key)
            return style
    raise RuntimeError("could not generate a unique filename after 1000 attempts")


def _pick_subdir(rng: random.Random) -> str:
    return rng.choice(_SUBDIRS)


def _write_bytes_builder(data: bytes) -> Builder:
    def _write(path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    return _write


# ``zipfile.ZipInfo`` created by ``ZipFile.writestr(name, data)`` (used by
# the reused OOXML/zip fixture builders) defaults ``date_time`` to the
# current wall-clock time, which would otherwise make every zip-shaped
# fixture (docx/xlsx/pptx/zip) non-byte-reproducible across runs even
# though this module never modifies the frozen fixture files themselves.
# Rewriting every member's timestamp to a fixed value after the fact
# restores full determinism without touching content or compression.
_FIXED_ZIP_DATETIME = (2020, 1, 1, 0, 0, 0)
_ZIP_SHAPED_TYPES = {"docx", "xlsx", "pptx", "zip"}


def _normalize_zip_timestamps(path: Path) -> None:
    data = path.read_bytes()
    try:
        src = zipfile.ZipFile(io.BytesIO(data))
        infos = src.infolist()
        comment = src.comment
    except zipfile.BadZipFile:
        return  # not actually a valid zip (shouldn't happen for these types)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
        out.comment = comment
        for info in infos:
            new_info = zipfile.ZipInfo(info.filename, date_time=_FIXED_ZIP_DATETIME)
            new_info.compress_type = info.compress_type
            out.writestr(new_info, src.read(info.filename))
    path.write_bytes(buf.getvalue())


# --------------------------------------------------------------------------
# Clean-corpus item catalogue: (builder, true_type, expected_stem_contains,
# expected_band). Content is fixed (not seeded) -- only naming/placement is
# randomized -- so the evidence each extractor finds, and therefore the
# expected band/stem, is fully predictable and was verified against each
# extractor module's own confidence-band logic (see docs/wp11-findings.md
# for the reasoning trail).
# --------------------------------------------------------------------------

_DUP_A = b"Board meeting minutes summary for duplicate detection test one.\n"
_DUP_B = b"Second duplicate content block for testing exact hash matching purposes and more.\n"


def _clean_item_specs() -> list[tuple[Builder, str, str, str]]:
    items: list[tuple[Builder, str, str, str]] = []

    def add(builder: Builder, true_type: str, stem_contains: str, band: str) -> None:
        items.append((builder, true_type, stem_contains.lower(), band))

    # -- OOXML (WP-01) --
    add(
        lambda p: make_docx(
            p, title="Annual Budget Review", creator="J. Smith", created="2019-03-12T00:00:00Z"
        ),
        "docx", "annual budget review", "high",
    )
    add(
        lambda p: make_docx(p, heading="Quarterly Roadmap", paragraph="Body text here today."),
        "docx", "quarterly roadmap", "medium",
    )
    add(
        lambda p: make_xlsx(p, sheet_names=("Revenue", "Expenses")),
        "xlsx", "revenue", "medium",
    )
    add(
        lambda p: make_pptx(p, slide_title="Board Presentation Overview"),
        "pptx", "board presentation overview", "medium",
    )

    # -- legacy office / RTF (WP-02) --
    add(
        lambda p: make_ole_doc_with_title(
            p, title="Legal Contract Draft", created=datetime(2018, 11, 2),
            body_text="Whereas the parties agree to the following terms.",
        ),
        "doc", "legal contract draft", "high",
    )
    add(
        lambda p: make_ole_xls_with_sheets(p, sheet_names=["Budget2020", "Forecast"]),
        "xls", "budget2020", "medium",
    )
    add(
        lambda p: make_ole_ppt_with_text(p, text="Kickoff meeting agenda for the new project"),
        "ppt", "kickoff meeting agenda", "medium",
    )
    add(
        lambda p: make_rtf_with_title(p, title="Employee Handbook 2020"),
        "rtf", "employee handbook 2020", "high",
    )

    # -- PDF (WP-03) --
    add(
        lambda p: make_pdf_with_metadata(
            p, title="Meeting Notes April", creation_date="D:20200415120000"
        ),
        "pdf", "meeting notes april", "high",
    )
    add(
        lambda p: make_pdf_with_first_page_text(
            p, lines=["Project Status Update", "", "Details follow below this line."]
        ),
        "pdf", "project status update", "medium",
    )

    # -- audio (WP-04) --
    add(
        lambda p: make_mp3_with_id3v2(
            p, artist="The Silver Foxes", album="Autumn Sessions", title="Homecoming", track="4"
        ),
        "mp3", "homecoming", "high",
    )
    add(
        lambda p: make_flac_with_tags(
            p, artist="Blue Ridge Trio", album="Live in the Valley", title="Sunrise", track="2"
        ),
        "flac", "sunrise", "high",
    )
    add(lambda p: make_wav(p, n_samples=4410), "wav", "audio", "low")

    # -- images (WP-05) --
    add(
        lambda p: make_jpeg_exif_datetime_model(
            p, dt="2021:07:14 18:03:22", model="Canon EOS 80D"
        ),
        "jpg", "canon eos 80d", "high",
    )
    add(
        lambda p: make_png_with_title(p, title="Family Reunion Summer"),
        "png", "family reunion summer", "medium",
    )
    add(lambda p: make_bmp_plain(p), "bmp", "photo", "low")
    add(lambda p: make_gif_plain(p), "gif", "photo", "low")

    # -- email (WP-07) --
    add(
        lambda p: p.write_bytes(
            make_eml(subject="Budget Review", from_="Jane Doe <jane@example.com>",
                     date="Tue, 08 Jul 2026 10:15:00 +0000")
        ),
        "eml", "budget review", "high",
    )
    add(
        lambda p: p.write_bytes(
            build_msg_bytes(
                subject="Team Sync Notes", sender_name="Alex Kim",
                submit_time=datetime(2026, 7, 5, 9, 30, tzinfo=timezone.utc),
            )
        ),
        "msg", "team sync notes", "high",
    )

    # -- archives (WP-09) --
    add(make_zip_with_comment, "zip", "family vacation photos summer", "high")
    add(make_zip_single_root, "zip", "photos-2019", "high")
    add(make_7z_flat_members, "7z", "bigfile", "medium")
    add(make_7z_single_root, "7z", "proj-1.0", "high")
    add(make_rar4_wellformed, "rar", "readme", "medium")

    # -- text family (WP-08) --
    add(
        lambda p: p.write_bytes(
            b"Quarterly Report Draft\n\nBody text follows this line with more numeric detail.\n"
        ),
        "txt", "quarterly report draft", "medium",
    )
    add(
        lambda p: p.write_bytes(make_html(title="Company Handbook Page")),
        "html", "company handbook page", "high",
    )
    add(
        lambda p: p.write_bytes(make_md_heading("Release Notes v2")),
        "md", "release notes v2", "medium",
    )
    add(
        lambda p: p.write_bytes(
            make_csv(["Name", "Amount", "Date"], [["Widget", "12", "2020-01-01"]])
        ),
        "csv", "name", "medium",
    )
    add(
        lambda p: p.write_bytes(make_json_object({"title": "Inventory Snapshot", "items": []})),
        "json", "inventory snapshot", "medium",
    )
    add(
        lambda p: p.write_bytes(make_xml("catalog", title="Product List")),
        "xml", "product list", "medium",
    )

    # -- video (WP-06) --
    add(make_mp4_with_title, "mp4", "vacation clip", "high")
    add(make_avi_with_info, "avi", "birthday party", "high")
    add(make_mkv_with_title, "mkv", "family reunion", "high")
    add(make_wmv_with_title, "wmv", "home movie", "high")

    # -- unknown / floor --
    add(
        lambda p: _shared_random_bytes(p, 2048, seed=777),
        "unknown", ".___", "floor",  # unknown type -> original name + ".___" marker
    )

    # -- duplicate pairs (identical content, different misleading names) --
    add(_write_bytes_builder(_DUP_A), "txt", "board meeting minutes", "low")
    add(_write_bytes_builder(_DUP_A), "txt", "board meeting minutes", "low")
    add(_write_bytes_builder(_DUP_B), "txt", "second duplicate content", "low")
    add(_write_bytes_builder(_DUP_B), "txt", "second duplicate content", "low")

    return items


# --------------------------------------------------------------------------
# Damage variants (only emitted when --damage is passed)
# --------------------------------------------------------------------------

_TRUNCATE_TYPES = ("docx", "mp3", "jpg", "pdf", "zip", "doc")
_ZERO_TYPES = ("mp4", "eml", "avi", "docx")


def _first_by_type(
    clean_written: list[tuple[Path, str]], wanted: tuple[str, ...]
) -> list[tuple[Path, str]]:
    out: list[tuple[Path, str]] = []
    seen: set[str] = set()
    for path, t in clean_written:
        if t in wanted and t not in seen and path.exists():
            out.append((path, t))
            seen.add(t)
    return out


def _generate_damage(
    dest: Path, rng: random.Random, clean_written: list[tuple[Path, str]], used: set[str]
) -> list[TruthRecord]:
    truth: list[TruthRecord] = []
    damage_dir = dest / "damaged"
    damage_dir.mkdir(parents=True, exist_ok=True)

    # -- truncated at 60% --
    for src, t in _first_by_type(clean_written, _TRUNCATE_TYPES):
        data = src.read_bytes()
        cut = int(len(data) * 0.6)
        dst = damage_dir / _random_name(rng, used)
        dst.write_bytes(data[:cut])
        truth.append(TruthRecord(dst.relative_to(dest).as_posix(), t, "", "floor"))

    # -- zeroed 4 KB block (offset chosen to leave the magic header intact) --
    for src, t in _first_by_type(clean_written, _ZERO_TYPES):
        data = bytearray(src.read_bytes())
        start = 300
        if len(data) > start + 256:
            end = min(len(data), start + 4096)
            for i in range(start, end):
                data[i] = 0
        dst = damage_dir / _random_name(rng, used)
        dst.write_bytes(bytes(data))
        truth.append(TruthRecord(dst.relative_to(dest).as_posix(), t, "", "floor"))

    # -- cross-glued: unrelated random-bytes head + tail of a real file --
    tail_candidates = _first_by_type(clean_written, ("zip", "mp4", "docx"))
    if tail_candidates:
        tail_src, _t = tail_candidates[0]
        scratch = damage_dir / ".scratch_head.bin"
        _shared_random_bytes(scratch, 2048, seed=rng.randint(0, 1_000_000))
        garbage_head = scratch.read_bytes()
        scratch.unlink()
        tail_data = tail_src.read_bytes()[-2048:]
        dst = damage_dir / _random_name(rng, used)
        dst.write_bytes(garbage_head + tail_data)
        truth.append(TruthRecord(dst.relative_to(dest).as_posix(), "unknown", "", "floor"))

    # -- empty file --
    dst = damage_dir / _random_name(rng, used)
    dst.write_bytes(b"")
    truth.append(TruthRecord(dst.relative_to(dest).as_posix(), "unknown", "", "floor"))

    # -- 2-3 pure random-bytes decoys --
    for _ in range(3):
        dst = damage_dir / _random_name(rng, used)
        _shared_random_bytes(dst, 2048, seed=rng.randint(0, 1_000_000))
        truth.append(TruthRecord(dst.relative_to(dest).as_posix(), "unknown", "", "floor"))

    return truth


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------


def generate(dest: Path, *, seed: int = 0, damage: bool = False) -> list[TruthRecord]:
    """Write a deterministic corpus under ``dest``; return its ground truth.

    Same ``(seed, damage)`` always produces a byte-identical tree (content
    is fixed; only names and subdirectory placement are seed-driven).
    """
    dest.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    used: set[str] = set()
    truth: list[TruthRecord] = []
    clean_written: list[tuple[Path, str]] = []

    for builder, true_type, stem_contains, band in _clean_item_specs():
        subdir = _pick_subdir(rng)
        name = _random_name(rng, used)
        path = dest / subdir / name if subdir else dest / name
        builder(path)
        if true_type in _ZIP_SHAPED_TYPES:
            _normalize_zip_timestamps(path)
        truth.append(TruthRecord(path.relative_to(dest).as_posix(), true_type, stem_contains, band))
        clean_written.append((path, true_type))

    if damage:
        truth.extend(_generate_damage(dest, rng, clean_written, used))

    return truth


def generate_tiny(dest: Path, n: int, *, seed: int = 0) -> None:
    """Write ``n`` tiny (~200 byte) files for the performance smoke test.

    No truth.jsonl is produced -- the perf test only cares about wall time,
    not type accuracy.
    """
    dest.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    used: set[str] = set()
    for i in range(n):
        path = dest / _random_name(rng, used)
        if i % 3 == 0:
            path.write_bytes(f"Recovered note number {i} with a bit of body text.\n".encode())
        else:
            data = bytearray(rng.randbytes(200))
            data[min(16, len(data) - 1)] = 0x00  # force binary classification
            path.write_bytes(bytes(data))


def write_truth(path: Path, records: list[TruthRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for rec in records:
            fh.write(json.dumps(asdict(rec), ensure_ascii=False))
            fh.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", help="destination directory for the generated corpus")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--damage", action="store_true", help="also emit damaged/decoy variants")
    args = parser.parse_args(argv)

    dest = Path(args.dest)
    truth = generate(dest, seed=args.seed, damage=args.damage)
    truth_path = dest.parent / "truth.jsonl"
    write_truth(truth_path, truth)
    print(f"Wrote {len(truth)} files to {dest}; truth -> {truth_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
