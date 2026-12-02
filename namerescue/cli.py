"""Command-line interface for NameRescue.

Subcommands mirror the pipeline stages (SPEC 4.1). Heavy modules are
imported lazily inside handlers so the package stays importable even when a
later work package's module is not yet present.

Exit codes: 0 success, 1 fatal, 2 completed-with-errors.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .core.config import load_config
from .core.log import setup_logging


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--work", required=True, help="work directory (holds inventory, plan, journal)")
    p.add_argument("-v", "--verbose", action="store_true", help="verbose logging")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="namerescue", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="walk a source tree and hash files")
    p_scan.add_argument("src", help="source directory to scan")
    _add_common(p_scan)
    p_scan.add_argument("--min-size", type=int, default=0, help="skip files smaller than N bytes")
    p_scan.add_argument("--include-ext", nargs="*", help="only scan these extensions")
    p_scan.add_argument("--limit", type=int, default=None, help="cap number of files (smoke test)")

    p_id = sub.add_parser("identify", help="detect true type from content")
    _add_common(p_id)
    p_id.add_argument("--force", action="store_true")
    p_id.add_argument("--limit", type=int, default=None)

    p_an = sub.add_parser("analyze", help="run extractors to gather naming evidence")
    _add_common(p_an)
    p_an.add_argument("--types", default=None, help="comma-separated types to limit to")
    p_an.add_argument("--force", action="store_true")
    p_an.add_argument("--limit", type=int, default=None)
    p_an.add_argument("--workers", type=int, default=1)

    p_dd = sub.add_parser(
        "dedupe", help="report exact-duplicate groups and write duplicates.csv (read-only)"
    )
    _add_common(p_dd)
    p_dd.add_argument("--out", default=None, help="duplicates.csv output path")

    p_pr = sub.add_parser("propose", help="build proposals and write plan.csv")
    _add_common(p_pr)
    p_pr.add_argument("--out", default=None, help="plan.csv output path")
    p_pr.add_argument(
        "--duplicates", choices=("skip", "quarantine"), default=None,
        help="exact duplicates: 'skip' (default) leaves them alone; 'quarantine' "
             "moves/copies them under a _duplicates folder",
    )
    p_pr.add_argument(
        "--flat", action="store_true",
        help="do not group files into type folders / keep the original folder structure",
    )

    p_ap = sub.add_parser("apply", help="execute a rename plan (journaled)")
    p_ap.add_argument("--plan", required=True, help="plan.csv path")
    p_ap.add_argument("--mode", choices=("rename", "copy"), default="rename")
    p_ap.add_argument("--dest", default=None, help="destination dir for --mode copy")
    p_ap.add_argument("--yes", action="store_true", help="skip confirmation")
    p_ap.add_argument("-v", "--verbose", action="store_true")

    p_un = sub.add_parser("undo", help="reverse an applied plan")
    p_un.add_argument("--journal", required=True, help="journal.jsonl path")
    p_un.add_argument("--yes", action="store_true")
    p_un.add_argument("-v", "--verbose", action="store_true")

    p_rp = sub.add_parser("report", help="render report.html")
    _add_common(p_rp)
    p_rp.add_argument("--out", default=None, help="report.html output path")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    # Determine work dir for logging (apply/undo derive it from their paths).
    if getattr(args, "work", None):
        work_dir = args.work
    elif getattr(args, "plan", None):
        work_dir = str(Path(args.plan).parent)
    elif getattr(args, "journal", None):
        work_dir = str(Path(args.journal).parent)
    else:
        work_dir = "."
    setup_logging(work_dir, verbose=getattr(args, "verbose", False))

    if args.command == "scan":
        from .core import scan

        added = scan.run(
            args.src, args.work, min_size=args.min_size,
            include_ext=args.include_ext, limit=args.limit,
        )
        print(f"scan: {added} new file(s) inventoried")
        return 0

    if args.command == "identify":
        from .core import identify

        n = identify.run(args.work, force=args.force, limit=args.limit)
        print(f"identify: {n} file(s) typed")
        return 0

    if args.command == "analyze":
        from .core import analyze

        only = set(args.types.split(",")) if args.types else None
        cfg = load_config(args.work)
        timeout = float(cfg.get("analyze", {}).get("timeout_seconds", 30))
        analyzed, errors = analyze.run(
            args.work, only_types=only, force=args.force,
            limit=args.limit, timeout=timeout,
        )
        print(f"analyze: {analyzed} analyzed, {errors} error(s)")
        return 2 if errors else 0

    if args.command == "dedupe":
        from .core import dedupe

        d = dedupe.run(args.work, out=args.out)
        print(
            f"dedupe: {d['groups']} duplicate group(s), {d['redundant']} redundant file(s) "
            f"of {d['records']}, {d['reclaimable_bytes'] / 1024 ** 3:.2f} GiB reclaimable "
            "(nothing was moved or deleted)"
        )
        return 0

    if args.command == "propose":
        from .core import propose

        counts = propose.run(
            args.work, out=args.out, flat=args.flat, duplicates=args.duplicates
        )
        print(
            f"propose: {counts['proposed']} proposed "
            f"({counts['floor']} floor-named, {counts['unknown']} unknown-type "
            f"kept as original name + marker), {counts['duplicates']} duplicate(s)"
        )
        return 0

    if args.command == "apply":
        from .core import apply

        counts = apply.run(args.plan, mode=args.mode, dest=args.dest, yes=args.yes)
        print(
            f"apply: {counts['applied']} applied, {counts['already']} already done, "
            f"{counts['skipped']} skipped, {counts['errors']} error(s)"
        )
        return 2 if counts["errors"] else 0

    if args.command == "undo":
        from .core import apply

        counts = apply.undo(args.journal, yes=args.yes)
        print(f"undo: {counts['undone']} undone, {counts['skipped']} skipped, "
              f"{counts['errors']} error(s)")
        return 2 if counts["errors"] else 0

    if args.command == "report":
        from .core import report

        out = report.run(args.work, out=args.out)
        print(f"report: written to {out}")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
