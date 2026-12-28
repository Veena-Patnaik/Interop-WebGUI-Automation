#!/usr/bin/env python3
"""Interop sanity suite -- command line entry point.

Runs on any machine with Python 3.8+ and network access to the LANforge
manager. No third-party packages are needed for the commands below.

    python run_sanity.py preflight --lab vizag
    python run_sanity.py inventory --lab vizag --os android
    python run_sanity.py upstream  --lab vizag
    python run_sanity.py columns   --lab vizag --endpoint /ports/1/list
    python run_sanity.py preflight --manager 192.168.10.6 --ssid NETGEAR_wpa2

    python run_sanity.py run --lab vizag --rows 13-32            # dry run
    python run_sanity.py run --lab vizag --rows 13-32 --live     # really act
    python run_sanity.py run --lab vizag --rows 13-19 --live --build 5.5.4

A `run` is a DRY RUN unless you pass --live. Rows that reboot devices, turn
Wi-Fi off or wipe saved profiles additionally need --allow-destructive.
"""

from __future__ import annotations

import argparse
import pathlib
import platform
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from isanity import config as config_mod                      # noqa: E402
from isanity import inventory as inventory_mod                # noqa: E402
from isanity import preflight as preflight_mod                # noqa: E402
from isanity import upstream as upstream_mod                  # noqa: E402
from isanity.errors import SanityError                        # noqa: E402
from isanity.lanforge import LanForge                         # noqa: E402
from isanity.model import short_version                       # noqa: E402
from isanity import actions as actions_mod                    # noqa: E402
from isanity import evidence as evidence_mod                  # noqa: E402
from isanity import known_issues as known_mod                 # noqa: E402
from isanity import report as report_mod                      # noqa: E402
from isanity import testcases as tc_mod
from isanity import tracker as tracker_mod                       # noqa: E402
from isanity import webgui as webgui_mod                      # noqa: E402

RULE = "-" * 78


def _bar(title: str) -> None:
    print(f"\n{title}\n{RULE}")


def _build_config(args) -> config_mod.Config:
    """CLI flags override the lab profile."""
    overrides = {
        "lab.manager": args.manager,
        "lab.rest_port": args.rest_port,
        "network.ssid": args.ssid,
        "network.security": args.security,
        "upstream.port": args.upstream,
        "run.build": getattr(args, "build", None),
        "run.tracker_xlsx": getattr(args, "tracker", None),
    }
    if args.upstream:
        overrides["upstream.mode"] = "explicit"
    return config_mod.load(args.lab, overrides)


def _connect(cfg) -> LanForge:
    return LanForge(
        cfg.require("lab.manager"),
        cfg.get("lab.rest_port", 8080),
        cfg.get("lab.timeout_s", 15),
    )


# -- commands --------------------------------------------------------------

def cmd_preflight(args) -> int:
    cfg = _build_config(args)
    lf = _connect(cfg)

    _bar("CONFIGURATION")
    print(f"  profile        : {cfg.source}")
    print(f"  lab            : {cfg.get('lab.name')}")
    print(f"  manager        : {lf.base}")
    print(f"  webgui         : http://{cfg.get('lab.manager')}:{cfg.get('lab.webgui_port')}")
    print(f"  target SSID    : {cfg.get('network.ssid')}  ({cfg.get('network.security')})")
    print(f"  OS in scope    : {', '.join(cfg.get('devices.include_os', []))}")
    print(f"  connect budget : {cfg.get('criteria.connect_timeout_s')}s"
          f"   reboot budget: {cfg.get('criteria.reboot_timeout_s')}s")

    report = preflight_mod.run(lf, cfg)

    if report.manager_version:
        _bar("MANAGER")
        print(f"  LANforge {report.manager_version}   build {report.manager_build}")

    if report.upstream is not None:
        _bar("UPSTREAM")
        print(f"  selected : {report.upstream.port}  {report.upstream.describe()}")
        for alias, ip, net, hits in report.upstream.candidates[1:]:
            print(f"  rejected : {alias:<8} {ip:<16} {net:<20} {hits} station(s)")

    inv = report.inventory
    if inv is not None:
        _bar(f"DEVICES IN SCOPE ({len(inv.devices)})")
        _print_devices(inv.devices, cfg.get("network.ssid"))

        if inv.pre_existing_phantom:
            _bar(f"PRE-EXISTING PHANTOM ({len(inv.pre_existing_phantom)}) "
                 f"-- recorded, not counted")
            for dev in inv.pre_existing_phantom:
                print(f"  {dev.display_id:<12} {dev.label[:24]:<24} {dev.os}")

        if inv.excluded:
            _bar(f"EXCLUDED ({len(inv.excluded)})")
            for dev, reason in inv.excluded:
                print(f"  {dev.display_id:<12} {dev.label[:24]:<24} {reason}")

        _bar("SUMMARY BY OS")
        counts = inv.os_counts()
        print("  " + ("  ".join(f"{k}={v}" for k, v in counts.items()) or "(none)"))

    if report.warnings:
        _bar("WARNINGS")
        for text in report.warnings:
            print(f"  ! {text}")

    _bar("VERDICT")
    if report.ok:
        print("  READY -- the lab is fit to run against.")
        return 0
    print("  BLOCKED -- not starting. Fix these first:")
    for text in report.blockers:
        print(f"    * {text}")
    return 2


def cmd_inventory(args) -> int:
    cfg = _build_config(args)
    lf = _connect(cfg)
    inv = inventory_mod.build(lf, cfg)
    devices = inv.by_os(args.os) if args.os else inv.devices
    _bar(f"DEVICES ({len(devices)})")
    _print_devices(devices, cfg.get("network.ssid"))
    return 0


def cmd_upstream(args) -> int:
    cfg = _build_config(args)
    lf = _connect(cfg)
    choice = upstream_mod.detect(lf, cfg, str(cfg.get("lab.manager")))
    print(f"{choice.port}\t{choice.describe()}")
    return 0


def cmd_columns(args) -> int:
    """Print the columns an endpoint supports. Useful after a LANforge upgrade."""
    cfg = _build_config(args)
    lf = _connect(cfg)
    cols = lf.available_columns(args.endpoint)
    if not cols:
        print(f"Could not enumerate columns for {args.endpoint}. The endpoint "
              f"may not support a 'fields' query.", file=sys.stderr)
        return 1
    _bar(f"COLUMNS -- {args.endpoint}  ({len(cols)})")
    for i in range(0, len(cols), 4):
        print("  " + "".join(f"{c:<26}" for c in cols[i:i + 4]).rstrip())
    return 0


def _print_devices(devices, ssid) -> None:
    if not devices:
        print("  (none)")
        return
    head = f"  {'res':<12} {'name':<24} {'os':<8} {'ip':<16} {'ssid':<18} {'rssi':>5}  {'ver':<8} state"
    print(head)
    print("  " + "-" * (len(head) - 2))
    for d in devices:
        rssi = f"{d.signal}" if d.signal is not None else "-"
        state = "ok" if (ssid and d.passes(ssid)) else d.why_not(ssid or "")
        print(f"  {d.display_id:<12} {d.label[:24]:<24} {d.os:<8} "
              f"{(d.ip or '-'):<16} {(d.ssid or d.adb_ssid or '-')[:18]:<18} "
              f"{rssi:>5}  {(short_version(d.sw_version) or '-'):<8} {state}")


# -- argument parsing ------------------------------------------------------

def _resolve_selection(args, cfg):
    """Work out which rows to run, and say where the choice came from.

    Precedence matches the rest of the tool: an explicit flag beats the
    tracker, which beats the default. Exactly one source is ever used, so the
    run banner can name it and you can see what you actually asked for.
    """
    tracker = getattr(args, "tracker", None) or cfg.get("run.tracker_xlsx")
    sheet = cfg.get("run.tracker_sheet")

    if getattr(args, "from_tracker", False):
        if not tracker:
            raise tracker_mod.TrackerError(
                "--from-tracker needs a tracker: pass --tracker <file.xlsx> "
                "or set run.tracker_xlsx in the lab profile.")
        rows = tracker_mod.rows_marked(tracker, sheet)
        if not rows:
            raise tracker_mod.TrackerError(
                f"no rows are ticked in the Run column of {tracker}. "
                f"Put an x against the rows you want and re-run.")
        return ",".join(map(str, rows)), f"Run column of {pathlib.Path(tracker).name}"

    if getattr(args, "rerun", None):
        if not tracker:
            raise tracker_mod.TrackerError(
                "--rerun needs a tracker: pass --tracker <file.xlsx> "
                "or set run.tracker_xlsx in the lab profile.")
        wanted = [s.strip().upper() for s in args.rerun.split(",") if s.strip()]
        rows = tracker_mod.rows_with_status(tracker, wanted, sheet)
        if not rows:
            raise tracker_mod.TrackerError(
                f"no row in {tracker} has Status in {wanted}. "
                f"Nothing to re-run.")
        return (",".join(map(str, rows)),
                f"rows marked {'/'.join(wanted)} in {pathlib.Path(tracker).name}")

    return args.rows, f"--rows {args.rows}"


def cmd_list(args) -> int:
    """Show what can be selected, and what the tracker says about each row."""
    cfg = _build_config(args)
    tracker = getattr(args, "tracker", None) or cfg.get("run.tracker_xlsx")
    sheet = cfg.get("run.tracker_sheet")

    entries = {}
    note = ""
    if tracker:
        try:
            entries = {e["row"]: e for e in tracker_mod.read(tracker, sheet)}
        except Exception as exc:
            note = f"  (tracker not read: {exc})"

    _bar("TESTCASES")
    print("  %-5s %-14s %-6s %-5s %-8s %s" %
          ("row", "area", "destr", "slow", "tracker", "title"))
    print("  " + "-" * 92)
    for c in tc_mod.select(None):
        e = entries.get(c.row, {})
        print("  %-5s %-14s %-6s %-5s %-8s %s" % (
            c.row, c.area[:14], "yes" if c.destructive else "",
            "yes" if c.slow else "", e.get("status", "") or "-",
            c.title[:46]))
    print()
    print("  destr = needs --allow-destructive;  slow = skipped by --quick")
    if note:
        print(note)
    elif entries:
        print(f"  tracker column shows the last recorded Status in "
              f"{pathlib.Path(tracker).name}")
    return 0


def cmd_run(args) -> int:
    """Run tracker rows end to end and write the reports."""
    import datetime

    cfg = _build_config(args)
    lf = _connect(cfg)

    try:
        spec, origin = _resolve_selection(args, cfg)
    except Exception as exc:                       # TrackerError / UnknownRows
        print(f"Selection failed: {exc}", file=sys.stderr)
        return 3

    try:
        cases = tc_mod.select(spec,
                              include_destructive=args.allow_destructive,
                              include_slow=not args.quick,
                              areas=args.area)
        requested = tc_mod.select(spec, areas=args.area)
    except tc_mod.UnknownRows as exc:
        print(f"Selection failed: {exc}", file=sys.stderr)
        return 3
    except ValueError as exc:
        print(f"Could not read --rows: {exc}", file=sys.stderr)
        return 3

    if not cases:
        print(f"No testcases match {origin} with the current filters.",
              file=sys.stderr)
        return 2

    held_back = [c.row for c in requested if c not in cases]

    dry_run = not args.live
    _bar("RUN")
    print(f"  lab       : {cfg.get('lab.name')}  ({cfg.require('lab.manager')})")
    print(f"  ssid      : {cfg.require('network.ssid')}  "
          f"[{cfg.get('network.security')}]")
    print(f"  rows      : {', '.join(str(c.row) for c in cases)}")
    print(f"  selected  : {origin}")
    print(f"  mode      : {'LIVE -- this will change device state' if args.live else 'DRY RUN -- nothing will be sent'}")
    if held_back:
        print(f"  held back : {held_back}  "
              f"({'add --allow-destructive' if not args.allow_destructive else 'slow rows skipped by --quick'})")

    started = datetime.datetime.now()

    # -- preflight ---------------------------------------------------------
    pre = preflight_mod.run(lf, cfg)
    print(f"  devices   : {pre.inventory.os_counts()}")
    if pre.upstream:
        print(f"  upstream  : {pre.upstream.describe()}")
    for w in pre.warnings:
        print(f"  warning   : {w}")
    if not pre.ok:
        print("\nPREFLIGHT FAILED -- not running anything:", file=sys.stderr)
        for b in pre.blockers:
            print(f"  ! {b}", file=sys.stderr)
        return 2

    # -- session -----------------------------------------------------------
    gui = None
    if any(c.area != "" for c in cases):
        gui = webgui_mod.from_config(cfg)
        ok = gui.login(cfg.require("lab.webgui_user"),
                       cfg.require("lab.webgui_password"))
        print(f"  webgui    : {'logged in' if ok else 'LOGIN FAILED'}")
        if not ok:
            print("\nCould not log in to the Interop WebGUI. Check "
                  "config/secrets.yaml.", file=sys.stderr)
            return 2

    run_id = args.run_id or datetime.datetime.now().strftime("run-%Y%m%d-%H%M%S")
    ev = evidence_mod.Evidence(cfg.get("run.artifacts_dir", "artifacts"),
                               run_id, enabled=not args.no_evidence)
    if ev.enabled:
        print(f"  artifacts : {ev.dir}")
        ev.snapshot(lf, "00_preflight")

    ctx = tc_mod.Context(
        cfg=cfg, lf=lf, gui=gui,
        actions=actions_mod.Actions(gui, cfg, dry_run=dry_run),
        inventory=pre.inventory, upstream=pre.upstream,
        evidence=ev, dry_run=dry_run, baseline=pre.inventory)

    known = known_mod.load()

    def announce(result):
        print()
        print(result.report())
        sys.stdout.flush()

    print(f"\n{RULE}")
    results = tc_mod.run_all(cases, ctx, known=known, on_result=announce)

    if ev.enabled:
        ev.snapshot(lf, "99_final")

    # -- reports -----------------------------------------------------------
    print(report_mod.console_summary(results))

    # The build the tester typed is a label and can be wrong or absent. The
    # manager's own sw version and build date are read from /resource during
    # preflight, so every artifact carries what was ACTUALLY under test
    # whether or not anyone remembered to pass --build.
    finished = datetime.datetime.now()
    meta = {
        "build": cfg.get("run.build") or "unspecified",
        "manager_sw_version": pre.manager_version or "",
        "manager_build_date": pre.manager_build or "",
        "lab": cfg.get("lab.name"), "manager": cfg.require("lab.manager"),
        "ssid": cfg.require("network.ssid"),
        "security": cfg.get("network.security") or "",
        "upstream": getattr(pre.upstream, "port", "") or "",
        "rows": args.rows or "all", "selected": origin,
        "mode": "live" if args.live else "dry-run",
        "allow_destructive": bool(args.allow_destructive),
        "run_id": run_id,
        "started": started.isoformat(timespec="seconds"),
        "finished": finished.isoformat(timespec="seconds"),
        "duration_s": round((finished - started).total_seconds(), 1),
        "generated": finished.isoformat(timespec="seconds"),
        "devices": pre.inventory.os_counts(),
        "harness_host": socket.gethostname(),
        "python": platform.python_version(),
    }
    out_dir = ev.dir if ev.enabled else Path(".")
    out_dir.mkdir(parents=True, exist_ok=True)
    written = [
        report_mod.write_json(out_dir / "results.json", results, meta),
        report_mod.write_junit(out_dir / "junit.xml", results),
        report_mod.write_html(out_dir / "report.html", results, meta),
        report_mod.write_csv(out_dir / "results.csv", results, meta),
        report_mod.write_checks_csv(out_dir / "checkpoints.csv", results, meta),
    ]

    tracker_src = args.tracker or cfg.get("run.tracker_xlsx")
    if tracker_src:
        dest = out_dir / (Path(tracker_src).stem + f"__{run_id}.xlsx")
        path, filled, problems = report_mod.write_tracker(
            tracker_src, dest, results, build=cfg.get("run.build"))
        if path:
            written.append(f"{path}  ({filled} row(s) filled)")
        for prob in problems:
            print(f"  tracker   : {prob}")

    _bar("REPORTS")
    for w in written:
        print(f"  {w}")

    code = report_mod.exit_code(results)
    print(f"\nexit {code}  "
          f"(0 clean / 1 product failure / 2 environment blocked / 3 harness error)")
    return code


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="run_sanity.py",
        description="Interop WebGUI / LANforge sanity automation",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--lab", default="vizag",
                        help="lab profile name in config/labs, or a path")
    common.add_argument("--manager", help="override the manager IP/hostname")
    common.add_argument("--rest-port", type=int, dest="rest_port",
                        help="override the LANforge REST port (default 8080)")
    common.add_argument("--ssid", help="override the target SSID")
    common.add_argument("--security", help="override the security mode")
    common.add_argument("--upstream", help="set the upstream port explicitly, "
                                           "e.g. 1.1.eth3 (disables auto-detect)")

    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("preflight", parents=[common],
                        help="check the lab is fit to test, change nothing")
    sp.add_argument("--build", help="build label for the report, e.g. 5.5.4")
    sp.set_defaults(func=cmd_preflight)

    sp = sub.add_parser("inventory", parents=[common], help="list devices")
    sp.add_argument("--os", help="filter: android | windows | linux | mac | ios")
    sp.set_defaults(func=cmd_inventory)

    sp = sub.add_parser("upstream", parents=[common],
                        help="print the detected upstream port")
    sp.set_defaults(func=cmd_upstream)

    sp = sub.add_parser("run", parents=[common],
                        help="run tracker rows and write the reports")
    sp.add_argument("--rows", default="13-32",
                    help="rows to run: '13-32', '13,19,25', or 'all'")
    sp.add_argument("--area", action="append", metavar="NAME",
                    help="only rows in this test area (configuration, controls, "
                         "performance); repeatable, combines with --rows")
    sp.add_argument("--from-tracker", action="store_true", dest="from_tracker",
                    help="run the rows ticked in the tracker's 'Run' column "
                         "instead of --rows")
    sp.add_argument("--rerun", metavar="STATUS",
                    help="run the rows whose last recorded tracker Status "
                         "matches, e.g. --rerun FAIL or --rerun FAIL,BLOCKED")
    sp.add_argument("--live", action="store_true",
                    help="actually send the requests. Without this the run is a "
                         "dry run and changes nothing.")
    sp.add_argument("--allow-destructive", action="store_true",
                    dest="allow_destructive",
                    help="also run rows that reboot devices, disable Wi-Fi or "
                         "wipe saved profiles (25, 26, 27, 28)")
    sp.add_argument("--quick", action="store_true",
                    help="skip the slow rows (reboot and the performance lane)")
    sp.add_argument("--build", help="build label for the report, e.g. 5.5.4")
    sp.add_argument("--tracker", help="path to the release tracker .xlsx; a "
                                      "filled copy is written to the artifacts "
                                      "folder (the original is never touched)")
    sp.add_argument("--run-id", dest="run_id",
                    help="name the artifacts folder (default: timestamp)")
    sp.add_argument("--no-evidence", action="store_true", dest="no_evidence",
                    help="do not write API snapshots")

    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("list", parents=[common],
                        help="show the testcases and what the tracker says")
    sp.add_argument("--tracker", help="path to the release tracker .xlsx")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("columns", parents=[common],
                        help="list the columns a REST endpoint supports")
    sp.add_argument("--endpoint", default="/ports/1/list")
    sp.set_defaults(func=cmd_columns)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except SanityError as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
