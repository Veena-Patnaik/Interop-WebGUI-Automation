"""Read the release tracker, so the spreadsheet can drive the run.

The tracker is the thing a tester already maintains by hand. Making it the
input as well as the output means you pick rows where you already think about
them -- in Excel -- instead of translating that into a --rows string and
getting it subtly wrong.

Read-only. Nothing here writes to the workbook; report.write_tracker does
that, and only ever to a copy.
"""

from __future__ import annotations

from pathlib import Path

# Markers accepted in a "Run" column. Anything else (including blank) is "no".
TRUTHY = {"x", "y", "yes", "run", "true", "1", "✓", "✔"}

SNO_KEYS = ("s.no", "s. no", "sno", "s no")
RUN_KEYS = ("run", "run?", "select", "selected", "include")


class TrackerError(Exception):
    """The tracker could not be read. Always actionable."""


def _open(path):
    try:
        import openpyxl
    except ImportError:
        raise TrackerError(
            "openpyxl is not installed, so the tracker cannot be read. "
            "pip install openpyxl, or select rows with --rows instead.")
    p = Path(path)
    if not p.exists():
        raise TrackerError(f"tracker not found at {p}")
    try:
        return openpyxl.load_workbook(p, data_only=True)
    except OSError as exc:
        raise TrackerError(
            f"could not read the tracker ({exc}). It is probably open in "
            f"Excel -- close it, or select rows with --rows instead.")


def _locate(ws):
    """(header_row, {lowercased column name: index}). Positions are not assumed:
    this sheet's data starts in column C, and that will not stay true."""
    for r in range(1, min(ws.max_row, 12) + 1):
        for c in range(1, ws.max_column + 1):
            if str(ws.cell(r, c).value or "").strip().lower() in SNO_KEYS:
                col = {}
                for cc in range(1, ws.max_column + 1):
                    key = str(ws.cell(r, cc).value or "").strip().lower()
                    if key:
                        col[key] = cc
                return r, col
    raise TrackerError("could not find the 'S.No' header row in the sheet")


def read(path, sheet=None) -> list:
    """Every data row as a dict: row, area, description, status, comments, jira, run."""
    wb = _open(path)
    ws = wb[sheet] if sheet else wb[wb.sheetnames[0]]
    header_row, col = _locate(ws)

    run_key = next((k for k in RUN_KEYS if k in col), None)

    def cell(r, key):
        c = col.get(key)
        return "" if not c else str(ws.cell(r, c).value or "").strip()

    out = []
    for r in range(header_row + 1, ws.max_row + 1):
        raw = ws.cell(r, col[next(k for k in SNO_KEYS if k in col)]).value
        try:
            sno = int(str(raw).strip())
        except (TypeError, ValueError):
            continue
        out.append({
            "row": sno,
            "area": cell(r, "test area"),
            "description": cell(r, "description"),
            "status": cell(r, "status").upper(),
            "comments": cell(r, "comments"),
            "jira": cell(r, "jira id"),
            "run": cell(r, run_key).lower() in TRUTHY if run_key else None,
            "sheet_row": r,
        })
    return out


def has_run_column(path, sheet=None) -> bool:
    wb = _open(path)
    ws = wb[sheet] if sheet else wb[wb.sheetnames[0]]
    _, col = _locate(ws)
    return any(k in col for k in RUN_KEYS)


def rows_marked(path, sheet=None) -> list:
    """Row numbers ticked in the tracker's Run column."""
    entries = read(path, sheet)
    if entries and entries[0]["run"] is None:
        raise TrackerError(
            "the tracker has no 'Run' column, so there is nothing to tick. "
            "Add a column headed 'Run' next to Status and put an x against "
            "the rows you want, or select them with --rows.")
    return [e["row"] for e in entries if e["run"]]


def rows_with_status(path, statuses, sheet=None) -> list:
    """Row numbers whose last recorded Status matches, e.g. re-run the failures."""
    want = {s.strip().upper() for s in statuses if s.strip()}
    return [e["row"] for e in read(path, sheet)
            if e["status"] and e["status"] in want]


def rows_in_area(path, areas, sheet=None) -> list:
    """Row numbers whose Test Area matches, case- and substring-insensitive."""
    want = [a.strip().lower() for a in areas if a.strip()]
    return [e["row"] for e in read(path, sheet)
            if any(w in e["area"].lower() for w in want)]
