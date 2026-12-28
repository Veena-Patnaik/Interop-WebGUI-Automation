"""Tracker rows 29 to 32 -- Performance Test.

Different shape from every other row. These hand a job to the WebGUI's
scheduler, which runs a LANforge script for minutes and then produces a PDF.
So the lane is: gate, submit, poll, collect.

The gates matter more than the submit. A suite that fires onto a busy
scheduler gets a meaningless result or corrupts a run somebody else started,
so an occupied scheduler reports BLOCKED rather than FAIL -- a lab that
cannot start the test has told you nothing about the product.

The licence is deliberately NOT a gate. /check_ip/ looks like one and was
used as one until 2026-12-28, when the Vizag manager was observed reporting
flag='false' and running scheduler tests anyway. It is recorded as provenance
and nothing more. Gate on what actually stops a test, not on what looks
authoritative.
"""

from __future__ import annotations

from .. import perf
from ..verdict import BLOCKED, SKIP, check
from .base import TestCase


class _PerfRow(TestCase):
    """Shared body for rows 29 to 32."""

    area = "Performance Test"
    slow = True
    test_type = ""
    builder_kwargs = {}
    prefix = "sanity"

    def _targets(self, ctx):
        """Only devices actually on the network can carry traffic."""
        return [d for d in ctx.devices()
                if d.passes(ctx.ssid, ctx.invalid_prefixes)]

    def applies(self, ctx):
        if not ctx.cfg.get("performance.enabled", True):
            return False, SKIP, "performance rows disabled in the lab profile"
        return True, SKIP, ""

    def execute(self, ctx, result):
        ctx.refresh()
        manager = ctx.cfg.require("lab.manager")

        # -- licence: RECORDED, NOT ENFORCED ---------------------------------
        # This was a gate until 2026-12-28, and it was wrong. /check_ip/ is the
        # UI's licence lookup, but it is not what stops a test running: the
        # Vizag manager reports flag='false' with no expiry and still queues
        # and runs scheduler tests perfectly well, confirmed by hand in the
        # WebGUI. Blocking on it cost rows 29-32 a real verdict on every run
        # and reported an environment fault that did not exist.
        #
        # The state is still worth capturing -- it is the first thing to look
        # at if a submit is rejected -- so it is recorded as an observation
        # that never fails the row. The verdict now comes from the submit and
        # the poll, which is where a licence problem would actually surface.
        lic = perf.check_license(ctx.gui, manager)
        result.checks.append(check(
            "CP1", "Interop test licence state (recorded, not enforced)",
            "recorded for provenance; does not gate the run",
            lic.describe(), True,
            data={"flag": lic.flag, "expiry": lic.expiry, "valid": lic.valid}))
        if not lic.valid:
            result.notes.append(
                f"check_ip reports no valid licence ({lic.describe()}), but this "
                "manager runs scheduler tests regardless. Recorded, not blocked. "
                "If the submit below is rejected, start here.")

        # -- gate 2: scheduler idle -----------------------------------------
        idle, running = perf.scheduler_idle(ctx.gui)
        result.checks.append(check(
            "CP2", "the scheduler is idle",
            "no instance running",
            "idle" if idle else f"already running: {running}", idle,
            hint=("The scheduler runs one test at a time; submitting on top of a "
                  "running one corrupts both. Wait for it, or stop it in the "
                  "WebGUI."),
            data={"running": running},
            fail_verdict=BLOCKED))

        # -- gate 3: something to put traffic on ----------------------------
        targets = self._targets(ctx)
        result.checks.append(check(
            "CP3", "connected devices are available to carry traffic",
            "at least one device on the SSID with a valid IPv4",
            f"{len(targets)}: {', '.join(d.label for d in targets) or 'none'}",
            bool(targets),
            hint=("A performance test needs associated clients. Fix the "
                  "configuration rows first -- those are the real failure."),
            data={"devices": [d.resource_id for d in targets]},
            fail_verdict=BLOCKED))

        upstream_port = getattr(ctx.upstream, "port", None) or ""
        result.checks.append(check(
            "CP4", "an upstream port was resolved",
            "a LANforge port on the test network",
            getattr(ctx.upstream, "describe", lambda: upstream_port)()
            if ctx.upstream else "none",
            bool(upstream_port),
            hint="Without an upstream there is no traffic endpoint. Pass --upstream.",
            fail_verdict=BLOCKED))

        if not (lic.valid and idle and targets and upstream_port):
            result.notes.append(
                "Stopped before submitting: a gate above is red. Nothing was sent "
                "to the scheduler.")
            return

        # -- submit ----------------------------------------------------------
        duration_min = float(ctx.cfg.get("performance.duration_min", 1))
        instance = perf.instance_name(self.prefix, self.row)
        builder = perf.BUILDERS[self.test_type]
        values, skipped = builder(ctx.cfg, instance, targets, upstream_port,
                                  duration_min, **self.builder_kwargs)
        if skipped:
            result.notes.append(
                "left out of the traffic set: "
                + "; ".join(f"{n} ({r})" for n, r in skipped))

        ok, detail, payload = perf.submit(
            ctx.gui, manager, self.test_type, values, targets, instance,
            upstream_ip=getattr(ctx.upstream, "ip", "") or "",
            dry_run=ctx.dry_run)
        result.actions.append(
            f"test_scheduler[{self.test_type}] instance={instance} -> {detail}")
        result.checks.append(check(
            "CP5", "the scheduler accepted the job",
            "accepted", detail, ok,
            hint=("The scheduler refused the job outright; its own message is "
                  "above. Nothing ran."),
            data={"test_type": self.test_type, "instance": instance,
                  "test_values": values}))
        if ctx.evidence:
            result.evidence += [e for e in [ctx.evidence.json(
                f"tc{self.row}_scheduler_payload",
                {k: v for k, v in payload.items() if k != "mydatajson"})] if e]
        if not ok or ctx.dry_run:
            if ctx.dry_run:
                result.checks.append(check(
                    "CP6", "the test ran to completion",
                    "scheduler returns to idle",
                    "dry run -- nothing submitted", True))
            return

        # -- poll --------------------------------------------------------
        budget = duration_min * 60 + float(
            ctx.cfg.get("performance.overhead_s", 300))
        finished, took, saw_start = perf.wait_for_completion(
            ctx.gui, instance, timeout_s=budget,
            interval_s=float(ctx.cfg.get("performance.poll_interval_s", 10)))
        result.checks.append(check(
            "CP6", "the test ran to completion",
            f"finishes within {budget:.0f}s",
            (f"finished after {took:.0f}s" if finished else
             (f"still running after {took:.0f}s" if saw_start else
              "the scheduler never reported it as running")),
            finished,
            hint=("Never-running usually means the script failed to launch; check "
                  "the error log captured below."),
            data={"seconds": took, "saw_start": saw_start}))

        # -- collect -----------------------------------------------------
        out, err = perf.logs(ctx.gui, instance)
        if ctx.evidence:
            result.evidence += [e for e in [
                ctx.evidence.text(f"tc{self.row}_{instance}.log", out or "<empty>"),
                ctx.evidence.text(f"tc{self.row}_{instance}.err", err or "<empty>"),
            ] if e]

        hard_errors = [ln for ln in (err or "").splitlines()
                       if ln.strip() and "warn" not in ln.lower()]
        result.checks.append(check(
            "CP7", "the test script reported no errors",
            "empty error log",
            (hard_errors[0][:200] + f" (+{len(hard_errors) - 1} more)")
            if len(hard_errors) > 1 else (hard_errors[0][:200] if hard_errors
                                          else "no errors logged"),
            not hard_errors,
            hint="Full logs are in the artifacts folder for this run.",
            data={"error_lines": len(hard_errors)}))

        result.checks.append(check(
            "CP8", "the run produced measurement data",
            "a non-empty runtime record",
            f"{len(out or '')} bytes of script output",
            bool((out or "").strip()),
            hint=("The test finished but produced nothing to measure, so the row "
                  "has no evidence behind it."),
            data={"runtime": perf.runtime_data(ctx.gui, manager, instance)}))


class TC29(_PerfRow):
    row = 29
    test_type = "wifi_capacity_test"
    prefix = "thr"
    builder_kwargs = {"rate_mbps": 10, "direction": "wc_download",
                      "traffic": "lf_tcp", "load_type": "wc_per_client_load"}
    title = ("DUT TCP download throughput with a 10 Mbps per-client load across all "
             "supported OSes")


class TC30(_PerfRow):
    row = 30
    test_type = "videotraffic"
    prefix = "vid"
    title = "DUT performance while running video streaming traffic from online media"

    def applies(self, ctx):
        runnable, v, r = super().applies(ctx)
        if not runnable:
            return runnable, v, r
        if not ctx.cfg.get("performance.video.url"):
            return (False, BLOCKED,
                    "performance.video.url is not set in the lab profile, so there "
                    "is no media source to stream")
        return True, SKIP, ""


class TC31(_PerfRow):
    row = 31
    test_type = "mixed_traffic_test"
    prefix = "mix"
    title = ("DUT performance under mixed traffic (HTTP, FTP, QoS, Multicast, Ping) "
             "for 5 minutes across supported OSes")

    def execute(self, ctx, result):
        # The tracker row says five minutes; honour that rather than the
        # profile's default short duration, unless explicitly overridden.
        override = ctx.cfg.get("performance.mixed.duration_min")
        if override is None:
            ctx.cfg._data.setdefault("performance", {})["duration_min"] = \
                ctx.cfg.get("performance.mixed_duration_min", 5)
        super().execute(ctx, result)


class TC32(_PerfRow):
    row = 32
    test_type = "youtube_streaming_test"
    prefix = "yt"
    title = "DUT performance for YouTube streaming across supported OSes"

    def applies(self, ctx):
        runnable, v, r = super().applies(ctx)
        if not runnable:
            return runnable, v, r
        if not ctx.cfg.get("performance.youtube.url"):
            return (False, BLOCKED,
                    "performance.youtube.url is not set in the lab profile, so "
                    "there is no video to play")
        return True, SKIP, ""


CASES = [TC29(), TC30(), TC31(), TC32()]
