"""Testcase base class, run context, and the runner.

A testcase never decides PASS/FAIL itself. It appends Check objects; the
runner rolls them up (worst wins), applies the known-issue list, times the
row and catches anything that escapes so a harness bug is reported as ERROR
rather than silently colouring a product row red.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .. import inventory as inventory_mod
from .. import poller
from ..errors import LabUnreachable, PreflightFailed
from ..verdict import (BLOCKED, ERROR, SKIP, Check, TestResult, Timer,
                       check, roll_up)


@dataclass
class Context:
    """Everything a testcase is allowed to touch."""

    cfg: object
    lf: object                      # LanForge REST, read-only verification
    gui: object = None              # authenticated WebGUI session
    actions: object = None          # the action layer
    inventory: object = None        # taken at preflight
    upstream: object = None
    evidence: object = None
    dry_run: bool = True
    results: list = field(default_factory=list)
    baseline: object = None    # the preflight inventory; set once, never refreshed

    @property
    def ssid(self):
        return self.cfg.require("network.ssid")

    @property
    def invalid_prefixes(self):
        return tuple(self.cfg.get("criteria.invalid_ip_prefixes",
                                  ["0.0.0.0", "169.254."]))

    def refresh(self):
        """Re-read the lab. Testcases must never reuse a stale inventory."""
        self.inventory = inventory_mod.build(self.lf, self.cfg)
        return self.inventory

    def devices(self, *os_names):
        """In-scope devices, optionally filtered by OS."""
        inv = self.inventory or self.refresh()
        return inv.by_os(*os_names) if os_names else list(inv.devices)

    def devices_including_phantom(self, *os_names):
        """In-scope devices PLUS ones that are currently phantom.

        Needed by any row whose whole job is to revive a device that is not
        checking in -- 'start the app' and 'reboot' both target exactly the
        devices that an inventory of healthy devices leaves out. Using
        devices() there is how row 21 (stop the app) silently strands every
        Android: they go phantom, drop out of the inventory, and row 23 finds
        nothing to restart.
        """
        from ..model import normalise_os
        inv = self.inventory or self.refresh()
        # Only resurrect devices that were healthy when the run started.
        # A device that was already phantom at preflight is a recorded lab
        # gap, not something this run broke -- chasing it turns a known-empty
        # slot into a product FAIL.
        alive_at_start = {self.identity(d)
                          for d in (self.baseline.devices if self.baseline
                                    else inv.devices)}
        pool = list(inv.devices) + [d for d in inv.pre_existing_phantom
                                    if self.identity(d) in alive_at_start]
        seen, out = set(), []
        for d in pool:
            if self.identity(d) in seen:
                continue
            seen.add(self.identity(d))
            out.append(d)
        if os_names:
            wanted = {normalise_os(n) for n in os_names}
            out = [d for d in out if d.os in wanted]
        return out

    @staticmethod
    def identity(dev):
        """A device id that survives an Interop app restart.

        LANforge reissues the resource id when an Android's app restarts
        (observed: 21DN4608 went 1.10 -> 1.32 across one stop/start), so any
        row that stops or starts the app must track the ADB serial instead.
        """
        return dev.adb_key or dev.resource_id

    def wait(self, watched, predicate, timeout_s, **kw):
        return poller.wait_for(self.lf, self.cfg, watched, predicate,
                               timeout_s, **kw)


class TestCase:
    """One tracker row."""

    row = 0
    area = ""
    title = ""
    destructive = False       # needs --allow-destructive
    slow = False              # minutes, not seconds

    def applies(self, ctx) -> tuple:
        """(runnable, verdict_if_not, reason). Default: always runnable."""
        return True, SKIP, ""

    def execute(self, ctx, result) -> None:
        raise NotImplementedError

    # -- shared checkpoint helpers ----------------------------------------

    @staticmethod
    def cp_population(devices, what, skipped=()) -> Check:
        """CP1 on nearly every row: is there anything of this kind to test?

        No device of the required OS is an ENVIRONMENT problem, not a product
        defect, so it reports BLOCKED. Reporting it as FAIL is the single
        easiest way to make a sanity tracker lie.
        """
        names = ", ".join(d.label for d in devices) or "none"
        note = ""
        if skipped:
            note = "  (untargetable: " + "; ".join(f"{n} - {r}" for n, r in skipped) + ")"
        return check(
            "CP1", f"{what} present and in scope",
            "at least one", f"{len(devices)}: {names}{note}",
            bool(devices),
            hint=("Nothing of this type is checked in to the manager. Cluster one "
                  "and re-run; this is a lab gap, not a product defect."),
            data={"count": len(devices),
                  "devices": [d.resource_id for d in devices]},
            fail_verdict=BLOCKED)

    @staticmethod
    def cp_accepted(action_result, cid="CP2") -> Check:
        """The WebGUI took the request. A 200 here proves queueing, not success."""
        if action_result.dry_run:
            return check(cid, "WebGUI accepted the request", "HTTP < 400",
                         "dry run -- not sent", True,
                         data={"payload_keys": sorted(action_result.payload)})
        detail = f"HTTP {action_result.status} from {action_result.endpoint}"
        if getattr(action_result, "error", ""):
            detail += f" -- {action_result.error}"
        return check(
            cid, "WebGUI accepted the request", "HTTP < 400", detail,
            action_result.ok,
            hint=("The WebGUI rejected the request outright. Check the Django log "
                  "on the manager; the device never heard about this."),
            data={"status": action_result.status,
                  "body": (action_result.body or "")[:300]})

    @staticmethod
    def cp_timeline(run, cid, what, timeout_s, hint="") -> list:
        """Turn a poll window into checkpoints: reached it, and stayed there."""
        detail = "; ".join(run.detail_lines()) or "no devices watched"
        checks = [check(
            cid, what, f"all within {timeout_s}s", run.summary() + " -- " + detail,
            not run.bad,
            hint=hint or ("Per-device reasons are above. A device that never got an "
                          "IP but did associate points at DHCP, not at the client."),
            data={"timelines": {k: vars(v) for k, v in run.timelines.items()},
                  "elapsed_s": run.elapsed_s})]

        flapped = [t for t in run.timelines.values() if t.flapped]
        checks.append(check(
            f"{cid}b", "no device dropped again after connecting",
            "no flapping", ", ".join(t.label for t in flapped) or "none stayed down",
            not flapped,
            hint=("These associated and then lost it inside the same window. That is "
                  "instability, not a clean pass -- worth a ticket even if the row "
                  "otherwise goes green."),
            data={"flapped": [t.label for t in flapped]}))
        return checks

    @staticmethod
    def cp_no_collateral(before, after, cid="CP9") -> Check:
        """Nothing healthy before the action became phantom because of it."""
        was_ok = {d.resource_id for d in before if d.online}
        now_bad = sorted(d.label for d in after
                         if d.resource_id in was_ok and d.phantom)
        return check(
            cid, "no previously-healthy device was knocked offline",
            "none", ", ".join(now_bad) or "none",
            not now_bad,
            hint=("These were checked in before the action and are phantom after it. "
                  "Collateral damage -- raise it even though the row's own devices "
                  "may have passed."),
            data={"lost": now_bad})


def _capture(ctx, result, tag):
    """Raw manager state for one row. Best-effort: evidence must never be the
    reason a row fails, but its absence must never be silent either.

    This lives in run_all, not in the individual rows, because relying on each
    row to remember left 15 of 20 rows with no evidence at all -- the verdicts
    were sound but unarguable against a developer who disputes them.
    """
    if ctx.evidence is None or not getattr(ctx.evidence, "enabled", False):
        return
    try:
        result.evidence += ctx.evidence.snapshot(ctx.lf, f"tc{result.row}_{tag}")
    except Exception as exc:                      # never fatal
        result.notes.append(f"evidence {tag}: not captured ({exc})")


def run_all(cases, ctx, known=None, on_result=None) -> list:
    """Run testcases in row order, newest state each time."""
    results = []
    for case in sorted(cases, key=lambda c: c.row):
        result = TestResult(row=case.row, area=case.area, title=case.title)
        with Timer(result):
            try:
                runnable, verdict_if_not, reason = case.applies(ctx)
                if not runnable:
                    result.checks.append(Check(
                        id="CP0", what="testcase is runnable in this environment",
                        expected="runnable", actual=reason, verdict=verdict_if_not,
                        hint=("Environment, not product. Do not record this row as a "
                              "product failure.") if verdict_if_not == BLOCKED else ""))
                else:
                    _capture(ctx, result, "before")
                    try:
                        case.execute(ctx, result)
                    finally:
                        # After an exception too: the state a row died in is
                        # the most useful snapshot it will ever produce.
                        _capture(ctx, result, "after")
            except (LabUnreachable, PreflightFailed) as exc:
                # The lab went away mid-row. That is the environment, not a
                # harness bug and not a product defect -- calling it ERROR
                # sends someone hunting through these scripts for nothing.
                result.checks.append(Check(
                    id="CPE", what="the lab stayed reachable for the whole row",
                    expected="reachable throughout",
                    actual=f"{type(exc).__name__}: {exc}", verdict=BLOCKED,
                    hint=("The manager stopped answering part-way through. Re-run "
                          "this row once the lab is stable; it proved nothing "
                          "either way.")))
            except Exception as exc:                      # genuine harness fault
                result.checks.append(Check(
                    id="CPX", what="the harness itself completed",
                    expected="no exception",
                    actual=f"{type(exc).__name__}: {exc}", verdict=ERROR,
                    hint=("This is a bug in the test scripts, not necessarily in the "
                          "product. The row is not evidence either way.")))
        result.verdict = roll_up(result.checks)
        if known:
            # In a dry run nothing was sent, so a known-failing row trivially
            # "passes". Reporting that as XPASS would send someone to close a
            # ticket on no evidence at all.
            known.apply(result, claim_xpass=not ctx.dry_run)
        results.append(result)
        ctx.results.append(result)
        if on_result:
            on_result(result)
    return results
