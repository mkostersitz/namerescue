"""``report`` stage: render a single self-contained ``report.html``.

Reads the inventory and produces one standalone HTML file (no external
CDN/CSS/JS/font/image references) covering: totals by type, a confidence
histogram, a filterable/sortable proposals table, and sections for
duplicates, unknowns, and errors. See SPEC 4.8.
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from . import dedupe
from .inventory import Record, read_records

# Histogram buckets over confidence in [0.0, 1.0]; each bucket is
# [lo, hi) except the last, which includes 1.0.
_BUCKET_EDGES = [0.0, 0.15, 0.5, 0.85, 1.01]
_BUCKET_LABELS = ["0.00-0.15", "0.15-0.50", "0.50-0.85", "0.85-1.00"]


def _best_candidate(rec: Record) -> dict[str, Any] | None:
    if not rec.candidates:
        return None
    return max(rec.candidates, key=lambda c: float(c.get("confidence", 0.0)))


def _best_confidence(rec: Record) -> float:
    best = _best_candidate(rec)
    if best is None:
        return 0.0
    try:
        return float(best.get("confidence", 0.0))
    except (TypeError, ValueError):
        return 0.0


def _proposal_source(rec: Record) -> str:
    src = rec.evidence.get("_proposal_source") if isinstance(rec.evidence, dict) else None
    if src:
        return str(src)
    best = _best_candidate(rec)
    if best is not None:
        return str(best.get("source", ""))
    return ""


def _bucket_index(conf: float) -> int:
    for i in range(len(_BUCKET_LABELS)):
        if _BUCKET_EDGES[i] <= conf < _BUCKET_EDGES[i + 1]:
            return i
    return len(_BUCKET_LABELS) - 1


def _totals_by_type(records: list[Record]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for rec in records:
        counts[rec.type] = counts.get(rec.type, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def _histogram(records: list[Record]) -> list[int]:
    buckets = [0] * len(_BUCKET_LABELS)
    for rec in records:
        buckets[_bucket_index(_best_confidence(rec))] += 1
    return buckets


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _render_totals_table(totals: dict[str, int]) -> str:
    if not totals:
        return "<p>No records.</p>"
    rows = "\n".join(
        f"<tr><td>{_esc(t)}</td><td>{n}</td></tr>" for t, n in totals.items()
    )
    return (
        "<table class=\"totals\">"
        "<thead><tr><th>Type</th><th>Count</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def _render_histogram(buckets: list[int]) -> str:
    total = max(sum(buckets), 1)
    rows = []
    for label, count in zip(_BUCKET_LABELS, buckets):
        pct = round(100.0 * count / total, 2)
        rows.append(
            "<div class=\"hist-row\">"
            f"<span class=\"hist-label\">{_esc(label)}</span>"
            "<span class=\"hist-bar-track\">"
            f"<span class=\"hist-bar\" style=\"width:{pct}%\"></span>"
            "</span>"
            f"<span class=\"hist-count\">{count}</span>"
            "</div>"
        )
    return f"<div class=\"histogram\">{''.join(rows)}</div>"


def _render_proposals_table(records: list[Record]) -> str:
    if not records:
        return "<p>No records.</p>"
    rows = []
    for rec in records:
        conf = _best_confidence(rec)
        source = _proposal_source(rec)
        proposed = f"{rec.dest_dir}/{rec.proposed}" if rec.dest_dir and rec.proposed else (rec.proposed or "")
        damaged = "yes" if rec.damaged else "no"
        rows.append(
            "<tr>"
            f"<td>{_esc(rec.src)}</td>"
            f"<td>{_esc(proposed)}</td>"
            f"<td>{_esc(rec.type)}</td>"
            f"<td data-sort=\"{conf}\">{conf:.2f}</td>"
            f"<td>{_esc(source)}</td>"
            f"<td>{_esc(damaged)}</td>"
            "</tr>"
        )
    body = "\n".join(rows)
    return (
        "<div class=\"proposals-toolbar\">"
        "<input type=\"text\" id=\"proposals-filter\" "
        "placeholder=\"Filter proposals (any column)…\">"
        "</div>"
        "<table class=\"proposals\" id=\"proposals-table\">"
        "<thead><tr>"
        "<th data-col=\"0\" data-type=\"text\">Source path</th>"
        "<th data-col=\"1\" data-type=\"text\">Proposed name</th>"
        "<th data-col=\"2\" data-type=\"text\">Type</th>"
        "<th data-col=\"3\" data-type=\"num\">Confidence</th>"
        "<th data-col=\"4\" data-type=\"text\">Proposal source</th>"
        "<th data-col=\"5\" data-type=\"text\">Damaged</th>"
        "</tr></thead>"
        f"<tbody>{body}</tbody></table>"
    )


_MAX_DUP_GROUPS = 500
_MAX_DUP_PATHS = 5


def _fmt_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def _render_duplicates(records: list[Record]) -> str:
    groups = dedupe.group_by_hash(records)
    if not groups:
        return "<p>No duplicates found.</p>"
    entries = []
    for group in groups.values():
        keep = dedupe.pick_canonical(group)
        extra = sorted((r for r in group if r is not keep), key=lambda r: r.src.lower())
        entries.append((keep, extra, len(extra) * keep.size))
    entries.sort(key=lambda e: (-e[2], e[0].src.lower()))
    redundant = sum(len(e[1]) for e in entries)
    reclaim = sum(e[2] for e in entries)

    rows = []
    for keep, extra, waste in entries[:_MAX_DUP_GROUPS]:
        shown = "<br>".join(_esc(r.src) for r in extra[:_MAX_DUP_PATHS])
        if len(extra) > _MAX_DUP_PATHS:
            shown += f"<br>&hellip; and {len(extra) - _MAX_DUP_PATHS} more"
        rows.append(
            "<tr>"
            f"<td>{_esc(keep.src)}<br><small>id {_esc(keep.id)}</small></td>"
            f"<td data-sort=\"{len(extra)}\">{len(extra)}</td>"
            f"<td data-sort=\"{waste}\">{_esc(_fmt_size(waste))}</td>"
            f"<td>{shown}</td>"
            "</tr>"
        )
    note = ""
    if len(entries) > _MAX_DUP_GROUPS:
        note = (f"<p>Showing the {_MAX_DUP_GROUPS} largest of {len(entries)} groups; "
                "run <code>namerescue dedupe</code> for the full list (duplicates.csv).</p>")
    return (
        f"<p>{len(entries)} duplicate group(s), {redundant} redundant file(s), "
        f"{_esc(_fmt_size(reclaim))} reclaimable. Nothing is deleted by NameRescue.</p>"
        "<table class=\"duplicates\">"
        "<thead><tr><th>Kept copy</th><th>Extra copies</th><th>Reclaimable</th>"
        "<th>Redundant copies</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>{note}"
    )


def _render_unknowns(records: list[Record]) -> str:
    unknowns = [r for r in records if r.type == "unknown"]
    if not unknowns:
        return "<p>No unknown files.</p>"

    explain = {
        "unknown:random": (
            "Random-looking data (head, middle and tail all ~8 bits/byte of entropy). "
            "No structure or metadata exists to recognize; typically encrypted, "
            "overwritten, or read from the wrong region of the disk."
        ),
        "unknown:zero-filled": "Sampled regions are entirely zero bytes.",
        "unknown:empty": "Zero-length files.",
        "unknown:unrecognized": (
            "Contains structure (not random) but matches no known format. "
            "Worth a manual look."
        ),
    }
    by_group: dict[str, list[Record]] = {}
    for r in unknowns:
        by_group.setdefault(r.group or "unknown:unrecognized", []).append(r)

    summary_rows = "\n".join(
        f"<tr><td>{_esc(g)}</td><td>{len(rs)}</td><td>{_esc(explain.get(g, ''))}</td></tr>"
        for g, rs in sorted(by_group.items(), key=lambda kv: -len(kv[1]))
    )
    parts = [
        "<p>Files of unknown type are never given a guessed extension. Their proposed "
        "name is the original name plus a <code>.___</code> marker.</p>",
        "<table class=\"unknown-groups\">"
        "<thead><tr><th>Group</th><th>Files</th><th>Meaning</th></tr></thead>"
        f"<tbody>{summary_rows}</tbody></table>",
    ]
    for g, rs in sorted(by_group.items(), key=lambda kv: -len(kv[1])):
        rows = "\n".join(
            f"<tr><td>{_esc(r.src)}</td><td>{r.size}</td><td>{_esc((r.dest_dir + '/' if r.dest_dir else '') + (r.proposed or ''))}</td></tr>"
            for r in rs
        )
        parts.append(
            f"<h3>{_esc(g)} ({len(rs)})</h3>"
            "<table class=\"unknowns\">"
            "<thead><tr><th>Source path</th><th>Size</th><th>Proposed</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>"
        )
    return "\n".join(parts)


def _render_errors(records: list[Record]) -> str:
    errored = [r for r in records if r.error]
    if not errored:
        return "<p>No errors.</p>"
    rows = "\n".join(
        f"<tr><td>{_esc(r.src)}</td><td>{_esc(r.error)}</td></tr>"
        for r in errored
    )
    return (
        "<table class=\"errors\">"
        "<thead><tr><th>Source path</th><th>Error</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


_CSS = """
:root { color-scheme: light dark; }
body { font-family: system-ui, -apple-system, Segoe UI, Arial, sans-serif;
       margin: 2rem; line-height: 1.4; }
h1 { margin-bottom: 0.2rem; }
h2 { margin-top: 2.5rem; border-bottom: 1px solid #8888; padding-bottom: 0.25rem; }
table { border-collapse: collapse; width: 100%; margin-top: 0.5rem; }
th, td { border: 1px solid #8886; padding: 0.35rem 0.6rem; text-align: left;
         font-size: 0.9rem; }
th { cursor: pointer; user-select: none; background: #80808022; }
th.sorted-asc::after { content: " \\25B2"; }
th.sorted-desc::after { content: " \\25BC"; }
tr:nth-child(even) { background: #80808011; }
.histogram { display: flex; flex-direction: column; gap: 0.35rem; max-width: 640px; }
.hist-row { display: grid; grid-template-columns: 100px 1fr 50px; align-items: center;
            gap: 0.5rem; }
.hist-bar-track { background: #80808033; border-radius: 3px; overflow: hidden;
                   height: 14px; }
.hist-bar { display: block; height: 100%; background: #4a90d9; }
.hist-count { text-align: right; }
.proposals-toolbar { margin-top: 0.75rem; }
#proposals-filter { width: 100%; max-width: 480px; padding: 0.4rem 0.6rem;
                     font-size: 0.95rem; }
.summary { color: #666; }
"""

_JS = """
(function () {
  var input = document.getElementById('proposals-filter');
  var table = document.getElementById('proposals-table');
  if (!table) { return; }
  var tbody = table.tBodies[0];
  var rows = Array.prototype.slice.call(tbody.rows);

  if (input) {
    input.addEventListener('input', function () {
      var q = input.value.toLowerCase();
      rows.forEach(function (row) {
        var text = row.textContent.toLowerCase();
        row.style.display = text.indexOf(q) === -1 ? 'none' : '';
      });
    });
  }

  var headers = table.tHead.rows[0].cells;
  var sortState = { col: -1, dir: 1 };
  Array.prototype.forEach.call(headers, function (th, colIndex) {
    th.addEventListener('click', function () {
      var type = th.getAttribute('data-type') || 'text';
      var dir = (sortState.col === colIndex) ? -sortState.dir : 1;
      sortState = { col: colIndex, dir: dir };
      Array.prototype.forEach.call(headers, function (h) {
        h.classList.remove('sorted-asc', 'sorted-desc');
      });
      th.classList.add(dir === 1 ? 'sorted-asc' : 'sorted-desc');

      var sorted = rows.slice().sort(function (a, b) {
        var ca = a.cells[colIndex];
        var cb = b.cells[colIndex];
        var va, vb;
        if (type === 'num') {
          va = parseFloat(ca.getAttribute('data-sort') || ca.textContent) || 0;
          vb = parseFloat(cb.getAttribute('data-sort') || cb.textContent) || 0;
        } else {
          va = ca.textContent.toLowerCase();
          vb = cb.textContent.toLowerCase();
        }
        if (va < vb) { return -1 * dir; }
        if (va > vb) { return 1 * dir; }
        return 0;
      });
      sorted.forEach(function (row) { tbody.appendChild(row); });
      rows = sorted;
    });
  });
})();
"""


def _render_html(records: list[Record]) -> str:
    totals = _totals_by_type(records)
    buckets = _histogram(records)
    n_dupes = sum(1 for r in records if r.duplicate_of)
    n_unknown = sum(1 for r in records if r.type == "unknown")
    n_errors = sum(1 for r in records if r.error)

    parts = [
        "<!doctype html>",
        "<html lang=\"en\"><head><meta charset=\"utf-8\">",
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">",
        "<title>NameRescue report</title>",
        f"<style>{_CSS}</style>",
        "</head><body>",
        "<h1>NameRescue report</h1>",
        f"<p class=\"summary\">{len(records)} record(s) &middot; "
        f"{n_dupes} duplicate(s) &middot; {n_unknown} unknown &middot; "
        f"{n_errors} error(s)</p>",
        "<h2>Totals by type</h2>",
        _render_totals_table(totals),
        "<h2>Confidence histogram</h2>",
        _render_histogram(buckets),
        "<h2>Proposals</h2>",
        _render_proposals_table(records),
        "<h2>Duplicates</h2>",
        _render_duplicates(records),
        "<h2>Unknowns</h2>",
        _render_unknowns(records),
        "<h2>Errors</h2>",
        _render_errors(records),
        f"<script>{_JS}</script>",
        "</body></html>",
    ]
    return "\n".join(parts)


def run(work_dir: str, *, out: str | None = None) -> str:
    """Render ``report.html`` from ``<work_dir>/inventory.jsonl``.

    Returns the output path as a string. Never raises on a missing or
    empty inventory; produces a minimal valid report instead.
    """
    inv_path = Path(work_dir) / "inventory.jsonl"
    out_path = Path(out) if out else Path(work_dir) / "report.html"

    try:
        records = read_records(inv_path)
    except (OSError, json.JSONDecodeError):
        records = []

    doc = _render_html(records)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")
    return str(out_path)
