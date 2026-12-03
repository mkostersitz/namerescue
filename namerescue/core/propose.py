"""``propose`` stage: turn evidence into a reviewable rename plan.

For each analyzed record: pick the best candidate (or apply a per-type
template when all its fields are present), sanitize, add the correct
extension, and resolve collisions. Exact-duplicate content (same sha256) is
renamed only once; later copies are marked ``duplicate_of`` / skipped.

Exact duplicates (same sha256): one canonical copy is named normally; the
rest are skipped (default) or quarantined under ``_duplicates/`` -- see
``dedupe.py`` and ``--duplicates``.

Files whose type could not be determined are never given a generated name or
a guessed extension: they keep their original name (original extension
included, as an unverified hint) plus a ``.___`` marker, and are tagged with
a ``group`` explaining why (random-looking, zero-filled, empty, other).

Layout: by default each file is also assigned a destination sub-folder
(``dest_dir``): a folder named after its type (``docx``, ``mov`` ...; unknown
files go to ``unknown/<reason>``) with the file's original directory path --
relative to the scanned root -- preserved underneath when it is known.
``[layout] group_by_type`` / ``keep_structure`` in config.toml (or
``propose --flat``) switch this off.

Output: the inventory is updated with ``proposed`` names, and a reviewable
``plan.csv`` (columns: id, src, proposed, action, confidence, source, group,
dest_dir, root) is written for the user to edit before ``apply``.
"""

from __future__ import annotations

import csv
import os
import re
from pathlib import Path
from typing import Any

from . import dedupe, inventory, types
from .config import load_config
from .inventory import Record
from .sanitize import sanitize_rel_dir, sanitize_stem

# Marker appended to files whose type could not be determined (configurable
# via ``[unknown] suffix`` in config.toml).
UNKNOWN_SUFFIX = ".___"

# Template placeholder: {field} or {field:0Nd} (zero-padded int).
_FIELD_RE = re.compile(r"\{(\w+)(?::0(\d+)d)?\}")


def _apply_template(template: str, fields: dict[str, Any]) -> str | None:
    """Render ``template`` from ``fields``; return None if any field is
    missing/empty (caller falls back to the candidate name)."""
    resolved: dict[str, str] = {}
    for name, width in _FIELD_RE.findall(template):
        raw = fields.get(name)
        if raw is None or str(raw).strip() == "":
            return None
        if width:
            try:
                resolved[name] = f"{int(raw):0{int(width)}d}"
            except (TypeError, ValueError):
                return None
        else:
            resolved[name] = str(raw).strip()
    return _FIELD_RE.sub(lambda m: resolved[m.group(1)], template)


def _best_candidate(rec: Record) -> dict[str, Any] | None:
    if not rec.candidates:
        return None
    # Highest confidence wins; ties broken by declaration order (stable sort).
    return max(rec.candidates, key=lambda c: float(c.get("confidence", 0.0)))


def _floor_name(rec: Record) -> str:
    """Generated when no usable candidate exists: '{type} {date} {id8}'."""
    date = (rec.mtime or "")[:10] or "nodate"
    return f"{rec.type} {date} {rec.id}"


def _common_root(records: list[Record]) -> str:
    """Best-guess scan root for records whose inventory predates ``src_root``:
    the deepest directory containing every such file ("" if there is none)."""
    dirs = [Path(r.src).parent.as_posix() for r in records if not r.src_root]
    if not dirs:
        return ""
    try:
        return Path(os.path.commonpath(dirs)).as_posix()
    except ValueError:  # e.g. files on different drives
        return ""


def _dest_dir(rec: Record, root: str, *, by_type: bool, keep_structure: bool) -> str:
    """Relative destination folder: ``<type>/<original sub-path>``."""
    parts: list[str] = []
    if by_type:
        if rec.type == types.UNKNOWN:
            reason = (rec.group or "").split(":", 1)[-1] or "unrecognized"
            parts += ["unknown", reason]
        else:
            parts.append(rec.type)
    if keep_structure and root:
        try:
            rel = Path(rec.src).parent.relative_to(root).as_posix()
        except ValueError:
            rel = ""
        if rel and rel != ".":
            parts.append(rel)
    return sanitize_rel_dir("/".join(parts))


def _unique(
    stem: str, ext: str, target_dir: Path, used: set[str], own_name: str = ""
) -> str:
    """Return a filename unique within ``used`` and on disk in ``target_dir``.

    ``own_name`` (lower-case) is the file's *current* name: it may exist on
    disk without being a collision, because the file would simply keep it.
    """
    def taken(name: str) -> bool:
        if name.lower() == own_name:
            return name.lower() in used
        return name.lower() in used or (target_dir / name).exists()

    base = f"{stem}{ext}"
    if not taken(base):
        used.add(base.lower())
        return base
    i = 2
    while True:
        cand = f"{stem} ({i}){ext}"
        if not taken(cand):
            used.add(cand.lower())
            return cand
        i += 1


def run(
    work_dir: str,
    *,
    out: str | None = None,
    flat: bool = False,
    duplicates: str | None = None,
) -> dict[str, int]:
    """Build proposals and write plan.csv. Returns summary counts.

    ``duplicates`` is ``"skip"`` (default: redundant copies are left alone
    and not copied/moved) or ``"quarantine"`` (they get a normal name but
    go under ``[dedupe] folder``, ``_duplicates`` by default).
    """
    inv_path = Path(work_dir) / "inventory.jsonl"
    plan_path = Path(out) if out else Path(work_dir) / "plan.csv"
    cfg = load_config(work_dir)
    templates: dict[str, str] = cfg.get("templates", {})

    records = inventory.read_records(inv_path)

    # A record marked applied whose source file is still in place was only
    # copied (or its move was undone): it is a normal candidate again, so a
    # re-run picks up improved evidence/naming. Moved files (source gone)
    # stay applied -- their ``src`` is stale.
    for r in records:
        if r.status == inventory.STATUS_APPLIED and Path(r.src).exists():
            r.status = inventory.STATUS_PROPOSED

    dedupe_cfg = cfg.get("dedupe", {})
    dup_mode = (duplicates or dedupe_cfg.get("action", "skip")).lower()
    if dup_mode not in ("skip", "quarantine"):
        raise ValueError(f"duplicates must be 'skip' or 'quarantine', not {dup_mode!r}")
    dup_folder: str = dedupe_cfg.get("folder", dedupe.DEFAULT_FOLDER)

    # Duplicate detection: one canonical record per sha256 (best typed /
    # intact / best-evidenced / meaningfully-named copy, or one already
    # applied). Everything past the analysis stage takes part, including
    # applied and skipped records, so canonical choice is stable on re-runs.
    candidates_in = [
        r for r in records
        if r.status not in (inventory.STATUS_SCANNED, inventory.STATUS_IDENTIFIED)
    ]
    canonical_of = {
        h: dedupe.pick_canonical(g) for h, g in dedupe.group_by_hash(candidates_in).items()
    }
    # Collision avoidance is per target directory (rename-in-place model);
    # apply re-checks against the real destination too.
    used_by_dir: dict[str, set[str]] = {}

    unknown_suffix: str = cfg.get("unknown", {}).get("suffix", UNKNOWN_SUFFIX)
    layout = cfg.get("layout", {})
    by_type = bool(layout.get("group_by_type", True)) and not flat
    keep_structure = bool(layout.get("keep_structure", True)) and not flat
    fallback_root = _common_root(records)

    counts = {"proposed": 0, "duplicates": 0, "floor": 0, "skipped": 0, "unknown": 0}

    for rec in records:
        # Only records that have been analyzed (or already proposed, on a
        # re-run) are eligible. Skip not-yet-analyzed records, and skip ones
        # already applied so a re-run of propose after apply never
        # recomputes against a now-stale ``src`` path. Skipped duplicates
        # are re-evaluated (their files never moved), so switching
        # ``--duplicates`` mode on a re-run works.
        if rec.status in (
            inventory.STATUS_SCANNED,
            inventory.STATUS_IDENTIFIED,
            inventory.STATUS_APPLIED,
        ):
            continue
        if rec.status == inventory.STATUS_SKIPPED and not rec.duplicate_of:
            continue

        canon = canonical_of.get(rec.sha256)
        quarantine = False
        if canon is not None and canon is not rec:
            rec.duplicate_of = canon.id
            counts["duplicates"] += 1
            if dup_mode != "quarantine":
                rec.proposed = None
                rec.status = inventory.STATUS_SKIPPED
                continue
            quarantine = True
        else:
            rec.duplicate_of = None

        root = rec.src_root or fallback_root
        rec.dest_dir = _dest_dir(rec, root, by_type=by_type, keep_structure=keep_structure)
        if quarantine:
            rec.dest_dir = sanitize_rel_dir(f"{dup_folder}/{rec.dest_dir}")
        src_parent = Path(rec.src).parent
        target_dir = Path(root) / rec.dest_dir if (root and rec.dest_dir) else src_parent
        dir_str = target_dir.as_posix()

        if rec.type == types.UNKNOWN:
            # No type was detected, so no extension may be claimed. Keep the
            # original name -- including its original extension, which is
            # only an unverified hint -- and append a marker: IMG_1.MOV ->
            # IMG_1.MOV.___ (never a generated name, never a guessed type).
            current = Path(rec.src).name
            base = current
            if base.lower().endswith(unknown_suffix.lower()):
                base = base[: -len(unknown_suffix)]
            safe = sanitize_stem(
                base, dir_len=len(dir_str) + 1, ext_len=len(unknown_suffix), fallback="unnamed"
            )
            used = used_by_dir.setdefault(dir_str, set())
            own = current.lower() if target_dir == src_parent else ""
            rec.proposed = _unique(safe, unknown_suffix, target_dir, used, own)
            rec.status = inventory.STATUS_PROPOSED
            rec.evidence = {**rec.evidence, "_proposal_source": rec.group or "unknown"}
            counts["unknown"] += 1
            counts["proposed"] += 1
            continue

        # Choose the raw stem: template > best candidate > floor name.
        stem_source = "floor"
        stem = None
        template = templates.get(rec.type)
        if template:
            stem = _apply_template(template, rec.evidence)
            if stem:
                stem_source = f"template:{rec.type}"
        if stem is None:
            best = _best_candidate(rec)
            if best is not None:
                stem = best["name"]
                stem_source = best.get("source", "candidate")
        if not stem:
            stem = _floor_name(rec)
            stem_source = "floor"
            counts["floor"] += 1

        safe = sanitize_stem(stem, dir_len=len(dir_str) + 1, ext_len=len(rec.ext))
        used = used_by_dir.setdefault(dir_str, set())
        rec.proposed = _unique(safe, rec.ext, target_dir, used)
        rec.status = inventory.STATUS_PROPOSED
        # Stash provenance for the plan/report without polluting evidence.
        rec.evidence = {**rec.evidence, "_proposal_source": stem_source}
        counts["proposed"] += 1

    inventory.write_records(inv_path, records)
    _write_plan(plan_path, records, fallback_root)
    return counts


def _write_plan(plan_path: Path, records: list[Record], fallback_root: str = "") -> None:
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    with plan_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "src", "proposed", "action", "confidence", "source",
                         "group", "dest_dir", "root"])
        for rec in records:
            root = rec.src_root or fallback_root
            if rec.status == inventory.STATUS_SKIPPED and rec.duplicate_of:
                writer.writerow([rec.id, rec.src, "", "skip",
                                 "", f"duplicate_of:{rec.duplicate_of}", rec.group, "", root])
                continue
            if not rec.proposed:
                continue
            best = _best_candidate(rec)
            conf = best["confidence"] if best else 0.0
            src_prov = (
                f"duplicate_of:{rec.duplicate_of}" if rec.duplicate_of
                else rec.evidence.get("_proposal_source", "")
            )
            writer.writerow(
                [rec.id, rec.src, rec.proposed, "rename", conf, src_prov, rec.group,
                 rec.dest_dir, root]
            )
