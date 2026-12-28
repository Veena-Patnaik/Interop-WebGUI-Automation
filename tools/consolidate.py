"""Merge several run folders into one report.

A full sanity pass is rarely one run: the destructive rows (25-28) are run
behind --allow-destructive in a separate pass, and any row re-run after a fix
lands in its own folder. This stitches them back into a single verdict per
row, taking the NEWEST run that contains each row, so a re-run supersedes the
original rather than appearing twice.

    python tools/consolidate.py --out artifacts/consolidated \
        artifacts/live-full artifacts/live-reboot artifacts/live-toggle

With no run folders it takes every artifacts/* that holds a live results.json.
"""
import argparse
import datetime
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from isanity import report
from isanity.verdict import Check, TestResult


def load_run(d: pathlib.Path):
    f = d / "results.json"
    if not f.is_file():
        return None
    data = json.loads(f.read_text(encoding="utf-8"))
    data["_dir"] = d
    return data


def rehydrate(row: dict) -> TestResult:
    return TestResult(
        row=row["row"], area=row.get("area", ""), title=row.get("title", ""),
        verdict=row["verdict"], jira=row.get("jira", ""),
        duration_s=row.get("duration_s", 0.0),
        notes=list(row.get("notes", [])),
        actions=list(row.get("actions", [])),
        evidence=list(row.get("evidence", [])),
        checks=[Check(id=c["id"], what=c["what"], expected=c["expected"],
                      actual=c["actual"], verdict=c["verdict"],
                      hint=c.get("hint", ""), data=c.get("data", {}))
                for c in row.get("checks", [])],
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="*", help="run folders; default: all live runs")
    ap.add_argument("--out", default="artifacts/consolidated")
    ap.add_argument("--include-dry", action="store_true",
                    help="also take rows from dry runs (default: live only)")
    args = ap.parse_args()

    root = pathlib.Path(__file__).resolve().parent.parent
    if args.runs:
        dirs = [pathlib.Path(r) for r in args.runs]
    else:
        dirs = sorted((root / "artifacts").iterdir())

    runs = []
    for d in dirs:
        if not d.is_dir():
            continue
        data = load_run(d)
        if not data:
            continue
        if not args.include_dry and data.get("meta", {}).get("mode") != "live":
            continue
        runs.append(data)

    if not runs:
        print("no runs found", file=sys.stderr)
        return 3

    # Newest run wins for any row it contains.
    runs.sort(key=lambda r: r.get("generated", ""))
    chosen, origin = {}, {}
    for data in runs:
        rid = data.get("meta", {}).get("run_id") or data["_dir"].name
        for row in data.get("rows", []):
            chosen[row["row"]] = rehydrate(row)
            origin[row["row"]] = (rid, data.get("generated", ""))

    results = [chosen[k] for k in sorted(chosen)]
    for r in results:
        rid, when = origin[r.row]
        r.notes = list(r.notes) + [f"source run: {rid} ({when})"]

    newest = runs[-1].get("meta", {})
    meta = {
        "build": newest.get("build", ""),
        "lab": newest.get("lab", ""),
        "manager": newest.get("manager", ""),
        "ssid": newest.get("ssid", ""),
        "upstream": newest.get("upstream", ""),
        "mode": "live (consolidated)",
        "rows": "%d-%d" % (min(chosen), max(chosen)),
        "run_id": "consolidated",
        "merged_from": ", ".join(
            r.get("meta", {}).get("run_id") or r["_dir"].name for r in runs),
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
    }

    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report.write_json(out / "results.json", results, meta)
    report.write_junit(out / "junit.xml", results)
    report.write_html(out / "report.html", results, meta)

    print(report.console_summary(results))
    print()
    print("merged %d run(s) -> %d row(s)" % (len(runs), len(results)))
    print("  from : %s" % meta["merged_from"])
    print("  wrote: %s" % (out / "report.html"))
    return report.exit_code(results)


if __name__ == "__main__":
    raise SystemExit(main())
