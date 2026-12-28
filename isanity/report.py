"""Reporting.

Four outputs, because four different people read a sanity run:

  console  the tester, live, while it runs
  JSON     the next script along -- the full record, nothing summarised away
  JUnit    CI. Every grader understands it; BLOCKED maps to 'skipped' so an
           unusable lab never shows up as a product failure on a dashboard.
  HTML     the person who was not there, afterwards
  CSV      the spreadsheet and the trend: one row per testcase, one row per
           checkpoint. Every row carries the build and manager identity, so
           CSVs from many runs concatenate into one sheet without a join.
  XLSX     the release tracker itself, which is the real per-build deliverable

The spreadsheet writer never edits the original in place. It writes a copy
into the run's artifacts folder with the Status, Comments and Jira columns
filled in, so the human merges deliberately rather than discovering their
tracker was rewritten underneath them.
"""

from __future__ import annotations

import csv
import datetime
import html
import io
import json
import shutil
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from .verdict import (BLOCKED, ERROR, FAIL, MANUAL, PASS, SKIP, XFAIL,
                      XPASS)

ORDER = [PASS, FAIL, BLOCKED, MANUAL, XFAIL, XPASS, SKIP, ERROR]
_COLOUR = {PASS: "#1a7f37", FAIL: "#cf222e", BLOCKED: "#9a6700", XFAIL: "#8250df",
           XPASS: "#bc4c00", SKIP: "#57606a", ERROR: "#a40e26",
           MANUAL: "#0969da"}


def tally(results) -> dict:
    out = {k: 0 for k in ORDER}
    for r in results:
        out[r.verdict] = out.get(r.verdict, 0) + 1
    return out


def exit_code(results) -> int:
    """0 clean, 1 product failure, 2 environment blocked, 3 harness error.

    BLOCKED deliberately does not share an exit code with FAIL: a CI job that
    cannot tell 'the product is broken' from 'the lab is down' trains people
    to ignore it.
    """
    verdicts = {r.verdict for r in results}
    if ERROR in verdicts:
        return 3
    if FAIL in verdicts:
        return 1
    if BLOCKED in verdicts:
        return 2
    return 0


# -- console ---------------------------------------------------------------

def console_summary(results, width=78) -> str:
    counts = tally(results)
    lines = ["", "=" * width, "SUMMARY", "=" * width,
             f"  {'row':>3}  {'verdict':<7} {'area':<18} title"]
    lines.append("  " + "-" * (width - 2))
    for r in sorted(results, key=lambda x: x.row):
        title = r.title if len(r.title) <= 44 else r.title[:41] + "..."
        lines.append(f"  {r.row:>3}  {r.verdict:<7} {r.area[:18]:<18} {title}")
    lines.append("  " + "-" * (width - 2))
    lines.append("  " + "   ".join(f"{k}={counts[k]}" for k in ORDER if counts.get(k)))

    product_fails = [r for r in results if r.verdict == FAIL]
    env_blocked = [r for r in results if r.verdict == BLOCKED]
    harness = [r for r in results if r.verdict == ERROR]

    if product_fails:
        lines += ["", "  PRODUCT FAILURES -- raise these:"]
        for r in product_fails:
            lines.append(f"    row {r.row}: {r.one_line_reason}")
    if env_blocked:
        lines += ["", "  BLOCKED BY ENVIRONMENT -- not product defects:"]
        for r in env_blocked:
            lines.append(f"    row {r.row}: {r.one_line_reason}")
    manual = [r for r in results if r.verdict == MANUAL]
    if manual:
        lines += ["", "  NEEDS A HUMAN -- machine checks are green, go and look:"]
        for r in manual:
            lines.append(f"    row {r.row}: {r.one_line_reason}")
    if harness:
        lines += ["", "  HARNESS ERRORS -- bugs in these scripts:"]
        for r in harness:
            lines.append(f"    row {r.row}: {r.one_line_reason}")
    lines.append("=" * width)
    return "\n".join(lines)


# -- machine-readable ------------------------------------------------------

def to_dict(results, meta=None) -> dict:
    return {
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
        "meta": meta or {},
        "counts": tally(results),
        "exit_code": exit_code(results),
        "rows": [{
            "row": r.row, "area": r.area, "title": r.title,
            "verdict": r.verdict, "jira": r.jira,
            "duration_s": round(r.duration_s, 2),
            "actions": r.actions, "notes": r.notes, "evidence": r.evidence,
            "checks": [{
                "id": c.id, "what": c.what, "expected": c.expected,
                "actual": c.actual, "verdict": c.verdict, "hint": c.hint,
                "data": c.data,
            } for c in r.checks],
        } for r in sorted(results, key=lambda x: x.row)],
    }


def write_json(path, results, meta=None):
    Path(path).write_text(json.dumps(to_dict(results, meta), indent=2, default=str),
                          encoding="utf-8")
    return str(path)


def write_junit(path, results, suite="interop-sanity"):
    counts = tally(results)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<testsuite name={quoteattr(suite)} tests="{len(results)}" '
           f'failures="{counts.get(FAIL, 0) + counts.get(ERROR, 0)}" '
           f'skipped="{sum(counts.get(k, 0) for k in (BLOCKED, SKIP, XFAIL, MANUAL))}">']
    for r in sorted(results, key=lambda x: x.row):
        name = quoteattr(f"row{r.row:02d} {r.title}")
        out.append(f'  <testcase classname={quoteattr(r.area or "sanity")} '
                   f'name={name} time="{r.duration_s:.2f}">')
        body = escape("\n".join(
            f"[{c.verdict}] {c.id} {c.what}\n  expected: {c.expected}"
            f"\n  actual  : {c.actual}" + (f"\n  -> {c.hint}" if c.hint else "")
            for c in r.checks))
        if r.verdict in (FAIL, ERROR):
            out.append(f'    <failure message={quoteattr(r.one_line_reason[:200])}>'
                       f'{body}</failure>')
        elif r.verdict in (BLOCKED, SKIP, XFAIL, MANUAL):
            out.append(f'    <skipped message={quoteattr(r.one_line_reason[:200] or r.verdict)}/>')
            out.append(f'    <system-out>{body}</system-out>')
        else:
            out.append(f'    <system-out>{body}</system-out>')
        out.append('  </testcase>')
    out.append('</testsuite>')
    Path(path).write_text("\n".join(out), encoding="utf-8")
    return str(path)


def write_html(path, results, meta=None):
    counts = tally(results)
    m = meta or {}
    def esc(x):
        return html.escape(str(x))

    rows = []
    for r in sorted(results, key=lambda x: x.row):
        checks = "".join(
            f'<tr class="chk"><td class="v" style="color:{_COLOUR.get(c.verdict, "#333")}">'
            f'{esc(c.verdict)}</td><td>{esc(c.id)}</td><td>{esc(c.what)}'
            f'<div class="xa"><b>expected</b> {esc(c.expected)}<br>'
            f'<b>actual</b> {esc(c.actual)}'
            + (f'<br><b>next</b> {esc(c.hint)}' if c.hint else "")
            + '</div></td></tr>'
            for c in r.checks)
        extra = ""
        if r.actions:
            extra += '<div class="xa"><b>sent</b><br>' + "<br>".join(
                esc(a) for a in r.actions) + '</div>'
        if r.notes:
            extra += '<div class="xa note"><b>notes</b><br>' + "<br>".join(
                esc(n) for n in r.notes) + '</div>'
        # Evidence is listed even when it is missing. A row whose raw capture
        # failed still looks authoritative in a report that simply omits the
        # section, and that is how an unarguable verdict becomes an arguable
        # one months later.
        if r.evidence:
            extra += ('<div class="xa"><b>evidence</b> (%d file(s), relative to '
                      'the artifacts folder)<br>' % len(r.evidence)) + "<br>".join(
                f'<code>{esc(e)}</code>' for e in r.evidence) + '</div>'
        elif r.verdict in (PASS, FAIL, XFAIL, XPASS):
            extra += ('<div class="xa note"><b>evidence</b> none captured for this '
                      'row &mdash; the verdict rests on the checkpoint data above '
                      'alone</div>')
        rows.append(
            f'<details{" open" if r.verdict in (FAIL, ERROR, BLOCKED) else ""}>'
            f'<summary><span class="badge" style="background:{_COLOUR.get(r.verdict, "#555")}">'
            f'{esc(r.verdict)}</span> <b>row {r.row}</b> &middot; {esc(r.title)} '
            f'<span class="dim">({r.duration_s:.1f}s{", " + esc(r.jira) if r.jira else ""})</span>'
            f'</summary>{extra}<table>{checks}</table></details>')

    chips = " ".join(
        f'<span class="badge" style="background:{_COLOUR[k]}">{k} {counts[k]}</span>'
        for k in ORDER if counts.get(k))

    Path(path).write_text(f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Interop sanity {esc(m.get('build', ''))}</title><style>
 body{{font:14px/1.5 ui-sans-serif,system-ui,sans-serif;margin:2rem auto;max-width:60rem;
      padding:0 1rem;color:#1f2328}}
 h1{{font-size:1.4rem;margin:0 0 .25rem}}
 .dim{{color:#656d76;font-weight:400}}
 .badge{{color:#fff;border-radius:2em;padding:.1em .7em;font-size:.78rem;font-weight:600}}
 details{{border:1px solid #d0d7de;border-radius:6px;padding:.6rem .8rem;margin:.5rem 0}}
 summary{{cursor:pointer}}
 table{{border-collapse:collapse;width:100%;margin-top:.6rem}}
 td{{border-top:1px solid #eaeef2;padding:.4rem .5rem;vertical-align:top}}
 td.v{{font-weight:700;white-space:nowrap;font-size:.8rem}}
 .xa{{color:#424a53;font-size:.85rem;margin-top:.3rem;background:#f6f8fa;
      padding:.4rem .6rem;border-radius:4px}}
 .note{{background:#fff8c5}}
 header{{border-bottom:1px solid #d0d7de;padding-bottom:.8rem;margin-bottom:1rem}}
</style></head><body><header>
<h1>Interop sanity &mdash; rows {esc(m.get('rows', ''))}</h1>
<p class="dim">build <b>{esc(m.get('build', 'unspecified'))}</b>
 &middot; LANforge {esc(m.get('manager_sw_version') or 'version unknown')}
 built {esc(m.get('manager_build_date') or 'date unknown')}</p>
<p class="dim">{esc(m.get('lab', ''))} &middot; manager {esc(m.get('manager', ''))}
 &middot; SSID {esc(m.get('ssid', ''))} &middot; upstream {esc(m.get('upstream', ''))}
 &middot; {esc(m.get('mode', ''))} &middot; run {esc(m.get('run_id', ''))}
 &middot; {esc(m.get('generated', datetime.datetime.now().isoformat(timespec='seconds')))}</p>
<p>{chips}</p>
<p class="dim">BLOCKED means the environment stopped the test, not that the product
failed. Do not record a BLOCKED row as a product defect.</p>
</header>{''.join(rows)}</body></html>""", encoding="utf-8")
    return str(path)


# -- CSV -------------------------------------------------------------------

# Every CSV row repeats the run context (build, build date, manager, run id).
# It is redundant inside one file and essential across many: a release's worth
# of runs can be concatenated into a single sheet and pivoted by build without
# anyone having to remember which folder a row came from.
_RUN_COLS = ["run_id", "generated", "build", "manager_build_date",
             "manager_sw_version", "lab", "manager", "ssid", "mode"]


def _run_cells(meta):
    m = meta or {}
    return [m.get(k, "") for k in _RUN_COLS]


def _joined(values):
    """Flatten to one cell.

    A checkpoint's `actual` is often several lines -- a device list, a
    before/after pair. Quoting keeps a multi-line cell legal CSV, but plenty
    of consumers (Excel's own importer among them) still split on the newline
    and shift every later column by one. Collapsing to spaces would be safe
    but would lose the structure, so each line becomes a ' | ' segment.
    """
    parts = []
    for v in values:
        for line in str(v).splitlines():
            line = line.strip()
            if line:
                parts.append(line)
    return " | ".join(parts)


def write_csv(path, results, meta=None):
    """One row per testcase -- the summary a release manager pivots on."""
    cols = _RUN_COLS + ["row", "area", "title", "verdict", "jira", "duration_s",
                        "checks_total", "checks_not_passed", "actions_sent",
                        "evidence_files", "notes"]
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in sorted(results, key=lambda x: x.row):
            bad = [c for c in r.checks if c.verdict != PASS]
            w.writerow(_run_cells(meta) + [
                r.row, r.area, r.title, r.verdict, r.jira,
                round(r.duration_s, 2), len(r.checks), len(bad),
                len(r.actions), len(r.evidence), _joined(r.notes),
            ])
    return str(path)


def write_checks_csv(path, results, meta=None):
    """One row per checkpoint -- the proof behind every verdict.

    This is the file to open when someone disputes a PASS. Each line states
    what was checked, what was expected, and what the lab actually returned.
    """
    cols = _RUN_COLS + ["row", "area", "title", "row_verdict", "check_id",
                        "what", "expected", "actual", "check_verdict", "hint"]
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in sorted(results, key=lambda x: x.row):
            for c in r.checks:
                w.writerow(_run_cells(meta) + [
                    r.row, r.area, r.title, r.verdict, c.id,
                    _joined([c.what]), _joined([c.expected]),
                    _joined([c.actual]), c.verdict, _joined([c.hint or ""]),
                ])
    return str(path)


# -- the release tracker ---------------------------------------------------

def write_tracker(src_xlsx, dest_xlsx, results, build=None):
    """Fill Status / Comments on a COPY of the release tracker.

    Returns (path, filled, problems). Needs openpyxl; without it the run still
    produces every other report and says so rather than failing.
    """
    try:
        import openpyxl
    except ImportError:
        return None, 0, ["openpyxl is not installed, so the tracker copy was "
                         "skipped. pip install openpyxl, or use the JSON report."]

    src, dest = Path(src_xlsx), Path(dest_xlsx)
    if not src.exists():
        return None, 0, [f"tracker not found at {src}"]

    problems = []
    try:
        shutil.copyfile(src, dest)
    except OSError as exc:
        return None, 0, [f"could not copy the tracker ({exc}); it is probably "
                         f"open in Excel. Close it and re-run."]

    wb = openpyxl.load_workbook(dest)
    ws = wb[wb.sheetnames[0]]

    # Locate the header row and the columns by name, rather than assuming
    # positions -- this sheet's data starts in column C, not column A, and
    # that will not stay true forever.
    header_row = None
    for r in range(1, min(ws.max_row, 12) + 1):
        for c in range(1, ws.max_column + 1):
            if str(ws.cell(r, c).value or "").strip().lower() in ("s.no", "s. no", "sno"):
                header_row = r
                break
        if header_row:
            break
    if not header_row:
        return str(dest), 0, ["could not find the 'S.No' header row in the sheet"]

    col = {}
    for c in range(1, ws.max_column + 1):
        key = str(ws.cell(header_row, c).value or "").strip().lower()
        if key:
            col[key] = c
    need = [k for k in ("s.no", "status") if k not in col]
    if need:
        return str(dest), 0, [f"tracker is missing column(s): {need}"]

    by_row = {r.row: r for r in results}
    filled = 0
    for r in range(header_row + 1, ws.max_row + 1):
        raw = ws.cell(r, col["s.no"]).value
        try:
            sno = int(str(raw).strip())
        except (TypeError, ValueError):
            continue
        res = by_row.get(sno)
        if not res:
            continue
        ws.cell(r, col["status"]).value = res.verdict
        if "comments" in col:
            note = res.one_line_reason
            if note and res.verdict == BLOCKED:
                note = "ENV (not a product defect): " + note
            if note:
                ws.cell(r, col["comments"]).value = note[:1000]
        if "jira id" in col and res.jira:
            ws.cell(r, col["jira id"]).value = res.jira
        filled += 1

    try:
        wb.save(dest)
    except OSError as exc:
        return None, 0, [f"could not save the tracker copy ({exc})"]
    return str(dest), filled, problems
