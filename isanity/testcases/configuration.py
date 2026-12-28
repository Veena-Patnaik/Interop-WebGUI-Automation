"""Tracker rows 13 to 19 -- Configuration.

Every row here is the same shape: push a Wi-Fi configuration at some set of
devices through the WebGUI, then prove against LANforge that they actually
got onto the network. The only thing that varies is which OSes are targeted.

Why the verification reads LANforge and not the WebGUI: the WebGUI's own
polling loop is the thing under test. If it is wrong about a device being
connected, a suite that believes it is wrong in exactly the same way.
"""

from __future__ import annotations

from .. import poller
from ..verdict import BLOCKED, SKIP, check
from .base import TestCase


class _ConfigureRow(TestCase):
    """Shared body for rows 13 and 15 to 19."""

    area = "Configuration"
    os_names = ()               # () means every OS in scope
    what = "devices"

    def _targets(self, ctx):
        return ctx.devices(*self.os_names) if self.os_names else ctx.devices()

    def applies(self, ctx):
        if self.os_names and not self._targets(ctx):
            pretty = "/".join(self.os_names)
            return (False, BLOCKED,
                    f"no {pretty} device is checked in to the manager, so there is "
                    f"nothing to configure")
        return True, SKIP, ""

    def execute(self, ctx, result):
        ctx.refresh()
        targets = self._targets(ctx)
        before = list(ctx.inventory.devices)
        ssid = ctx.ssid
        timeout = int(ctx.cfg.get("criteria.connect_timeout_s", 120))

        result.checks.append(self.cp_population(targets, self.what))
        if not targets:
            return

        if ctx.evidence:
            result.evidence += [e for e in
                                [ctx.evidence.devices(f"tc{self.row}_before", before)]
                                if e]

        # Record what each device was on beforehand, so "it was already there"
        # is visible rather than being mistaken for a successful reconfigure.
        already = [d.label for d in targets if d.passes(ssid, ctx.invalid_prefixes)]
        result.checks.append(check(
            "CP2", "starting state recorded",
            "recorded",
            (f"{len(already)}/{len(targets)} were already on {ssid} before the "
             f"request: {', '.join(already) or 'none'}"),
            True, data={"already_connected": already}))

        action = ctx.actions.configure_wifi(
            targets, ssid=ssid,
            upstream=getattr(ctx.upstream, "port", None) or "")
        result.actions.append(action.describe())
        result.checks.append(self.cp_accepted(action, cid="CP3"))
        if action.skipped:
            result.notes.append(
                "untargetable: " + "; ".join(f"{n} ({r})" for n, r in action.skipped))

        if ctx.dry_run:
            result.checks.append(check(
                "CP4", "devices connected to the configured SSID",
                f"all on {ssid} within {timeout}s",
                "dry run -- no request was sent, so nothing was verified",
                True, data={"dry_run": True}))
            return

        run = ctx.wait(targets, poller.connected_to(ssid, ctx.invalid_prefixes),
                       timeout_s=timeout,
                       settle_s=float(ctx.cfg.get("criteria.settle_s", 10)))
        result.checks += self.cp_timeline(
            run, "CP4", f"every targeted device reached {ssid} with a valid IPv4",
            timeout)

        # Timing is the tracker's actual acceptance criterion, so state it.
        times = [t.first_ok_s for t in run.timelines.values()
                 if t.first_ok_s is not None]
        if times:
            result.checks.append(check(
                "CP5", "connect time within the agreed limit",
                f"<= {timeout}s for every device",
                f"slowest {max(times):.0f}s, median "
                f"{sorted(times)[len(times) // 2]:.0f}s",
                max(times) <= timeout,
                hint="Association is happening but too slowly; usually DHCP or roaming.",
                data={"first_ok_s": times}))

        after = ctx.refresh().devices
        result.checks.append(self.cp_no_collateral(before, after))
        if ctx.evidence:
            result.evidence += [e for e in
                                [ctx.evidence.devices(f"tc{self.row}_after", after)]
                                if e]


class TC13(_ConfigureRow):
    row = 13
    os_names = ("android",)
    what = "Android devices"
    title = ("Configuration can be applied to all Android devices to connect to a "
             "WPA2-secured SSID")


class TC14(TestCase):
    """Row 14: switching between SSIDs on iOS.

    Two configures back to back -- onto the alternate SSID, then back onto the
    primary -- with a full verification after each. A single configure cannot
    distinguish 'switched' from 'was already there'.
    """

    row = 14
    area = "Configuration"
    title = "Switching between SSIDs can be applied to all iOS devices"

    def applies(self, ctx):
        if not ctx.devices("ios"):
            return (False, BLOCKED,
                    "no iOS device is checked in to the manager; iOS is out of scope "
                    "for this rig")
        if not ctx.cfg.get("network.alt_ssid"):
            return (False, BLOCKED,
                    "network.alt_ssid is not set in the lab profile, so there is no "
                    "second SSID to switch to")
        return True, SKIP, ""

    def execute(self, ctx, result):
        ctx.refresh()
        targets = ctx.devices("ios")
        result.checks.append(self.cp_population(targets, "iOS devices"))
        if not targets:
            return

        primary = ctx.ssid
        alt = ctx.cfg.get("network.alt_ssid")
        alt_pw = ctx.cfg.get("network.alt_password", ctx.cfg.get("network.password"))
        timeout = int(ctx.cfg.get("criteria.connect_timeout_s", 120))

        for idx, (ssid, pw, cid) in enumerate(
                ((alt, alt_pw, "CP3"), (primary, None, "CP5")), start=1):
            action = ctx.actions.configure_wifi(
                targets, ssid=ssid, password=pw,
                upstream=getattr(ctx.upstream, "port", None) or "")
            result.actions.append(f"switch {idx}: " + action.describe())
            result.checks.append(self.cp_accepted(action, cid=cid))
            if ctx.dry_run:
                continue
            run = ctx.wait(targets, poller.connected_to(ssid, ctx.invalid_prefixes),
                           timeout_s=timeout, settle_s=5)
            result.checks += self.cp_timeline(
                run, f"{cid}x", f"switch {idx}: every iOS device moved to {ssid}",
                timeout)


class TC15(_ConfigureRow):
    row = 15
    os_names = ("ios",)
    what = "iOS devices"
    title = ("Configuration can be applied to all iOS devices to connect to a "
             "WPA2-secured SSID")


class TC16(_ConfigureRow):
    row = 16
    os_names = ("windows",)
    what = "Windows devices"
    title = ("Configuration can be applied to all Windows devices to connect to a "
             "WPA2-secured SSID")


class TC17(_ConfigureRow):
    row = 17
    os_names = ("linux",)
    what = "Linux devices"
    title = ("Configuration can be applied to all Linux devices to connect to a "
             "WPA2-secured SSID")


class TC18(_ConfigureRow):
    row = 18
    os_names = ("mac",)
    what = "Mac devices"
    title = ("Configuration can be applied to all Mac devices to connect to a "
             "WPA2-secured SSID")


class TC19(_ConfigureRow):
    """Row 19: all OSes in ONE request.

    This is not rows 13 to 18 repeated. It is the mixed-payload case: a single
    /configure_wifi/ carrying Android serials and laptop resources together.
    Past breakage has been in that mixed path specifically, so the row also
    checks that more than one OS was actually represented.
    """

    row = 19
    area = "Configuration"
    os_names = ()
    what = "devices across all supported OSes"
    title = ("Configuration can be applied simultaneously to devices across all "
             "supported OSes to connect to a WPA2-secured SSID")

    def execute(self, ctx, result):
        super().execute(ctx, result)
        kinds = sorted({d.os for d in self._targets(ctx)})
        result.checks.append(check(
            "CP6", "the single request really did span several OSes",
            "2 or more OS families in one payload",
            f"{len(kinds)}: {', '.join(kinds) or 'none'}",
            len(kinds) >= 2,
            hint=("With only one OS present this row is just a repeat of the "
                  "per-OS row above -- it does not exercise the mixed payload."),
            data={"os_families": kinds},
            fail_verdict=BLOCKED))


CASES = [TC13(), TC14(), TC15(), TC16(), TC17(), TC18(), TC19()]
