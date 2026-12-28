"""Tracker rows 20 to 28 -- Controls.

These rows drive the device rather than the network: mirror its screen, stop
and start the Interop app, reboot it, toggle its Wi-Fi, wipe its saved
profiles.

Three of them are destructive in a way the configuration rows are not --
reboot (25), Wi-Fi disable (26) and forget-all-networks (28) each leave the
lab worse off if the suite dies halfway. Rows 26 and 28 therefore always run
their own repair step, and the whole group is gated behind --allow-destructive.
"""

from __future__ import annotations

import socket
import time
import urllib.error
import urllib.request

from .. import poller
from ..verdict import BLOCKED, MANUAL, SKIP, check
from .base import TestCase


def _probe(host, port, timeout=5.0):
    """Is a TCP service answering? Used for the mirroring service."""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True, f"{host}:{port} accepted a TCP connection"
    except OSError as exc:
        return False, f"{host}:{port} refused the connection ({exc})"


def _http_probe(url, timeout=8.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            code = getattr(resp, "status", resp.code)
            return code < 400, f"HTTP {code} from {url}"
    except urllib.error.HTTPError as exc:
        return exc.code < 500, f"HTTP {exc.code} from {url}"
    except OSError as exc:
        return False, f"no answer from {url} ({exc})"


class TC20(TestCase):
    """Row 20: screen mirroring across all supported OSes.

    Honest scope note. Whether a mirrored screen is actually *rendering* is a
    visual judgement a script cannot make, so this row never claims a product
    PASS on its own. What it does do is take the two checks that are objective
    -- is the mirroring service listening, and does it accept a session for a
    real device -- so that the human only has to look at the picture when the
    plumbing is already proven good. Those two caught the 18 Nov failure
    ('WS closed: socket hang up') without anyone opening a browser.
    """

    row = 20
    area = "Controls"
    title = "Screen mirroring can be performed on devices across all supported OSes"

    def execute(self, ctx, result):
        ctx.refresh()
        targets = ctx.devices()
        result.checks.append(self.cp_population(targets, "devices"))

        host = ctx.cfg.require("lab.manager")
        port = int(ctx.cfg.get("mirroring.port", 8000))

        up, detail = _probe(host, port)
        result.checks.append(check(
            "CP2", "the screen-mirroring service is listening",
            f"{host}:{port} open", detail, up,
            hint=("ws-scrcpy is not running on the manager. Mirroring cannot work "
                  "for any device until it is -- this is the failure seen on "
                  "18 Nov as 'WS closed: socket hang up'."),
            fail_verdict=BLOCKED))

        if up:
            ok, detail = _http_probe(f"http://{host}:{port}/")
            result.checks.append(check(
                "CP3", "the mirroring service answers an HTTP request",
                "HTTP < 400", detail, ok,
                hint="The port is open but the app behind it is not serving."))

        androids = [d for d in targets if d.os == "android" and d.adb_key]
        result.checks.append(check(
            "CP4", "mirrorable Android devices are enrolled",
            "at least one", f"{len(androids)}: "
            f"{', '.join(d.label for d in androids) or 'none'}",
            bool(androids),
            hint="Mirroring is driven over ADB; without an enrolled Android there is "
                 "nothing to mirror.",
            fail_verdict=BLOCKED))

        # Deliberately not a PASS: the picture itself still needs an eye on it.
        result.checks.append(check(
            "CP5", "the mirrored picture renders and is interactive",
            "a human confirms the screen appears and responds",
            "not verified -- this check requires a person",
            False,
            hint=("Open the WebGUI, start mirroring on one device per OS and look at "
                  "it. Everything above it is green, so if the picture is fine the "
                  "row is a PASS; record that in the tracker by hand."),
            fail_verdict=MANUAL))
        result.notes.append(
            "Partly automated by design. The plumbing is machine-checked; the "
            "picture is not. Treat a green CP2-CP4 as 'safe to go and look'.")


class _AppRow(TestCase):
    """Shared body for rows 21 to 24: stop/start the Interop app."""

    area = "Controls"
    os_name = "android"
    verb = "stop"

    def _pool(self, ctx):
        """Starting the app targets stopped devices, so phantoms must be in.

        Stopping it only makes sense for devices that are actually running.
        """
        return (ctx.devices_including_phantom(self.os_name) if self.verb == "start"
                else ctx.devices(self.os_name))

    def applies(self, ctx):
        pool = self._pool(ctx)
        if not pool:
            return (False, BLOCKED,
                    f"no {self.os_name} device is known to the manager")
        if self.os_name == "android" and not [d for d in pool if d.adb_key]:
            return (False, BLOCKED,
                    "Android devices are present but none is enrolled over ADB, so "
                    "the app cannot be driven")
        return True, SKIP, ""

    def execute(self, ctx, result):
        ctx.refresh()
        targets = [d for d in self._pool(ctx)
                   if self.os_name != "android" or d.adb_key]
        before = list(ctx.inventory.devices)
        result.checks.append(self.cp_population(
            targets, f"{self.os_name} devices with the Interop app"))
        if not targets:
            return

        running_before = [d.label for d in targets if d.online]
        result.checks.append(check(
            "CP2", "starting app state recorded",
            "recorded",
            f"{len(running_before)}/{len(targets)} checked in before the request: "
            f"{', '.join(running_before) or 'none'}",
            True, data={"running_before": running_before}))

        fn = ctx.actions.stop_app if self.verb == "stop" else ctx.actions.start_app
        action = fn(targets)
        result.actions.append(action.describe())
        result.checks.append(self.cp_accepted(action, cid="CP3"))

        if ctx.dry_run:
            result.checks.append(check(
                "CP4", f"the app actually {self.verb}ped",
                "state change observed", "dry run -- nothing sent", True))
            return

        want_present = (self.verb == "start")
        timeout = int(ctx.cfg.get(
            f"criteria.app_{self.verb}_timeout_s", 90))

        # Which signal actually tracks the app. `phantom` alone is NOT it:
        # for an Android, phantom means LANforge cannot reach the device over
        # ADB, which stays false when only the app is stopped. The app's own
        # instance id is the direct evidence -- it clears when the app stops
        # and changes when it restarts. Both are watched and both reported,
        # because this is the row where a wrong signal quietly invents a
        # defect that is not there.
        baseline_app = {ctx.identity(d): (d.app_id or "") for d in targets}

        def predicate(dev):
            was = baseline_app.get(ctx.identity(dev), "")
            now = dev.app_id or ""
            if want_present:
                if dev.phantom:
                    return False, "still not checked in to the manager"
                if not now:
                    return False, "checked in but reports no running app instance"
                return True, (f"running, app instance {now}"
                              + (" (restarted)" if was and now != was else ""))
            if dev.phantom:
                return True, "no longer checked in -- app stopped"
            if was and not now:
                return True, "app instance cleared -- app stopped"
            if was and now != was:
                return True, f"app instance changed {was} -> {now} -- app restarted"
            return False, (f"still checked in and still reporting the same app "
                           f"instance ({now or 'none'}); no observable change")

        run = ctx.wait(targets, predicate, timeout_s=timeout, settle_s=0,
                       key=ctx.identity)
        result.checks += self.cp_timeline(
            run, "CP4",
            f"every targeted device showed the app {self.verb}ped", timeout,
            hint=("Watched both the device's check-in state and its app instance "
                  "id. If the WebGUI returned 200 (CP3 green) but neither moved, "
                  "the request was accepted and had no effect -- confirm on the "
                  "handset before raising it, since only the device itself can "
                  "settle whether the app is really still up."))

        if self.verb == "stop" and action.ok and run.bad:
            result.notes.append(
                "The WebGUI accepted the stop and reported success, but no "
                "observable change followed. Worth checking the handset by hand "
                "before filing: this row's evidence is indirect.")

        after = ctx.refresh().devices
        if self.verb == "start":
            result.checks.append(self.cp_no_collateral(before, after))


class TC21(_AppRow):
    row = 21
    os_name = "android"
    verb = "stop"
    title = "The Interop application can be stopped on Android devices"


class TC22(_AppRow):
    row = 22
    os_name = "ios"
    verb = "stop"
    title = "The Interop application can be stopped on iOS devices"


class TC23(_AppRow):
    row = 23
    os_name = "android"
    verb = "start"
    title = "The Interop application can be started on Android devices"


class TC24(_AppRow):
    row = 24
    os_name = "ios"
    verb = "start"
    title = "The Interop application can be started on iOS devices"


class TC25(TestCase):
    """Row 25: reboot every supported OS at once.

    Reboot is not a WebGUI route. Its button calls the LANforge CLI
    (reboot_os) underneath, so that is what this drives -- POST to
    /cli-json/reboot_os per resource.

    The acceptance criterion is the one in the test spec: back on the manager
    within five minutes.
    """

    row = 25
    area = "Controls"
    destructive = True
    slow = True
    title = "All supported OS devices can be rebooted simultaneously"

    def execute(self, ctx, result):
        ctx.refresh()
        targets = [d for d in ctx.devices_including_phantom()
                   if str(d.resource_id).split(".")[-1].isdigit()]
        before = list(ctx.inventory.devices)
        result.checks.append(self.cp_population(targets, "devices"))
        if not targets:
            return

        manager_resource = str(ctx.cfg.get("lab.manager_resource", "1.1")).split(".")[-1]
        sent, refused = [], []
        for dev in targets:
            shelf, _, resource = str(dev.resource_id).partition(".")
            if resource == manager_resource:
                refused.append((dev.label, "this is the manager itself"))
                continue
            status, body = ctx.lf.cli("reboot_os",
                                      {"shelf": int(shelf or 1), "resource": int(resource)},
                                      dry_run=ctx.dry_run)
            sent.append((dev.label, status, body[:80]))
        result.actions.append(
            f"reboot_os -> {len(sent)} resource(s) via LANforge CLI"
            + (f" (refused {len(refused)})" if refused else ""))

        result.checks.append(check(
            "CP2", "the manager itself was never a reboot target",
            "excluded", ", ".join(f"{n} ({r})" for n, r in refused) or
            "manager not in the target list",
            True,
            data={"refused": refused}))

        bad = [(n, s, b) for n, s, b in sent if s is not None and s >= 400]
        result.checks.append(check(
            "CP3", "LANforge accepted every reboot command",
            "HTTP < 400 for each",
            "; ".join(f"{n}: HTTP {s}" for n, s, _ in bad) or
            f"{len(sent)} command(s) accepted",
            not bad, data={"sent": sent}))

        if ctx.dry_run:
            result.checks.append(check(
                "CP4", "devices came back after the reboot",
                "all back within the limit", "dry run -- nothing was rebooted", True))
            return

        timeout = int(ctx.cfg.get("criteria.reboot_timeout_s", 300))
        watched = [d for d in targets if d.label not in {n for n, _ in refused}]
        # A reboot is "went away, then came back". Scoring it as "present"
        # passes a device that has not begun rebooting yet, and then flags the
        # genuine reboot as flapping.
        seen_down = set()
        run = ctx.wait(watched, poller.went_down_and_came_back(seen_down),
                       timeout_s=timeout, settle_s=10, key=ctx.identity)
        result.checks += self.cp_timeline(
            run, "CP4", "every rebooted device went down and checked back in",
            timeout,
            hint=("A device that never comes back is either not rebooting or not "
                  "auto-starting the Interop agent on boot. Both are real defects; "
                  "the 18 Nov run saw 20 of 30 here. A device that never went "
                  "down at all did not accept the reboot command."))

        never_went_down = [d.label for d in watched
                           if d.resource_id not in seen_down]
        result.checks.append(check(
            "CP4c", "every device actually rebooted",
            "all observed going down",
            ", ".join(never_went_down) or "all went down and returned",
            not never_went_down,
            hint=("These never dropped off the manager, so they did not reboot at "
                  "all -- the command was accepted and ignored. That is a "
                  "different defect from failing to come back."),
            data={"never_went_down": never_went_down}))

        after = ctx.refresh().devices
        reconnected = [d.label for d in after
                       if d.resource_id in {t.resource_id for t in targets}
                       and d.passes(ctx.ssid, ctx.invalid_prefixes)]
        result.checks.append(check(
            "CP5", "devices rejoined the Wi-Fi network after rebooting",
            f"all back on {ctx.ssid}",
            f"{len(reconnected)}/{len(targets)}: {', '.join(reconnected) or 'none'}",
            len(reconnected) == len(targets),
            hint=("Checked in but not back on Wi-Fi means the saved profile did not "
                  "survive the reboot -- a separate defect from failing to boot."),
            data={"reconnected": reconnected}))


class _WifiToggleRow(TestCase):
    area = "Controls"
    destructive = True
    state = "disable"

    def execute(self, ctx, result):
        ctx.refresh()
        targets = ctx.devices()
        before = list(ctx.inventory.devices)
        result.checks.append(self.cp_population(targets, "devices"))
        if not targets:
            return

        kinds = sorted({d.os for d in targets})
        result.checks.append(check(
            "CP2", "the request spans every OS family present",
            "all in-scope OS families in one payload",
            f"{len(kinds)}: {', '.join(kinds)}", bool(kinds),
            data={"os_families": kinds}))

        # A device whose radio was already off before the run cannot prove
        # anything about "enable". Counting it is how a laptop somebody left
        # with Wi-Fi switched off turns into a product defect every build.
        prior_down = [d for d in targets
                      if not d.passes(ctx.ssid, ctx.invalid_prefixes)]
        if self.state == "enable" and prior_down:
            result.checks.append(check(
                "CP2b", "devices excluded because they were already off",
                "recorded",
                f"{len(prior_down)} of {len(targets)} were not associated before "
                f"the run: " + ", ".join(
                    f"{d.label} ({d.why_not(ctx.ssid, ctx.invalid_prefixes)})"
                    for d in prior_down),
                True, data={"excluded": [d.label for d in prior_down]}))
            result.notes.append(
                "Not scored against: " + ", ".join(d.label for d in prior_down)
                + ". These were already off the network before the run, so "
                  "re-enabling Wi-Fi proves nothing about them. Fix them in the "
                  "lab and they will be scored next time.")

        action = ctx.actions.toggle_wifi(targets, self.state)
        result.actions.append(action.describe())
        result.checks.append(self.cp_accepted(action, cid="CP3"))

        if ctx.dry_run:
            result.checks.append(check(
                "CP4", f"Wi-Fi actually went {self.state}d",
                "state change observed", "dry run -- nothing sent", True))
            return

        timeout = int(ctx.cfg.get("criteria.wifi_toggle_timeout_s", 90))
        if self.state == "disable":
            run = ctx.wait(targets, poller.disconnected(), timeout_s=timeout)
            what = "every device dropped its Wi-Fi association"
        else:
            scored = [d for d in targets if d not in prior_down]
            if not scored:
                result.checks.append(check(
                    "CP4", "every device re-associated", "at least one to score",
                    "every in-scope device was already off the network before "
                    "the run, so there is nothing to prove here",
                    False,
                    hint="Get the devices onto the SSID first, then re-run.",
                    fail_verdict=BLOCKED))
                return
            run = ctx.wait(scored,
                           poller.connected_to(ctx.ssid, ctx.invalid_prefixes),
                           timeout_s=timeout, settle_s=5)
            what = f"every device re-associated to {ctx.ssid} with a valid IPv4"
        result.checks += self.cp_timeline(run, "CP4", what, timeout)


class TC26(_WifiToggleRow):
    """Row 26: disable Wi-Fi everywhere.

    Always followed by a re-enable, whatever the verdict. Leaving a lab full of
    devices with their radios off is how the next person's run fails for no
    reason.
    """

    row = 26
    state = "disable"
    title = "Wi-Fi can be disabled simultaneously on devices across all supported OSes"

    def execute(self, ctx, result):
        try:
            super().execute(ctx, result)
        finally:
            if not ctx.dry_run:
                try:
                    repair = ctx.actions.toggle_wifi(ctx.devices(), "enable")
                    result.notes.append(
                        "Wi-Fi re-enabled afterwards so the lab is left usable: "
                        + repair.describe())
                except Exception as exc:
                    result.notes.append(
                        f"WARNING: could not re-enable Wi-Fi afterwards ({exc}). "
                        f"Turn it back on before the next run.")


class TC27(_WifiToggleRow):
    row = 27
    state = "enable"
    title = "Wi-Fi can be enabled simultaneously on devices across all supported OSes"


class TC28(TestCase):
    """Row 28: forget all saved networks on Android.

    Known open issue WC-2086 -- 'Forget all networks' and 'clear wifi profiles'
    behave differently. The known-issue list turns the failure into XFAIL, so
    this row does not keep the suite red, but it is still run and still
    reported. If it starts passing it comes out as XPASS and somebody goes and
    closes the ticket.

    Reconfigures afterwards, because a row whose whole point is to wipe saved
    profiles would otherwise strand every Android for the rest of the run.
    """

    row = 28
    area = "Controls"
    destructive = True
    title = "Able to forget all networks on Android devices"

    def applies(self, ctx):
        if not [d for d in ctx.devices("android") if d.adb_key]:
            return False, BLOCKED, "no ADB-enrolled Android device is checked in"
        return True, SKIP, ""

    def execute(self, ctx, result):
        ctx.refresh()
        targets = [d for d in ctx.devices("android") if d.adb_key]
        result.checks.append(self.cp_population(targets, "Android devices"))
        if not targets:
            return

        on_ssid = [d.label for d in targets if d.on_ssid(ctx.ssid)]
        result.checks.append(check(
            "CP2", "devices had a saved network to forget",
            "at least one associated beforehand",
            f"{len(on_ssid)}/{len(targets)} on {ctx.ssid}: "
            f"{', '.join(on_ssid) or 'none'}",
            bool(on_ssid),
            hint="Nothing was saved, so forgetting it proves nothing.",
            fail_verdict=BLOCKED))

        try:
            action = ctx.actions.forget_networks(targets)
            result.actions.append(action.describe())
            result.checks.append(self.cp_accepted(action, cid="CP3"))

            if ctx.dry_run:
                result.checks.append(check(
                    "CP4", "saved profiles were actually cleared",
                    "devices drop the SSID", "dry run -- nothing sent", True))
                return

            timeout = int(ctx.cfg.get("criteria.forget_timeout_s", 60))
            run = ctx.wait(targets, poller.disconnected(), timeout_s=timeout)
            result.checks += self.cp_timeline(
                run, "CP4",
                "every Android dropped the network after forgetting it", timeout,
                hint=("A device still on the SSID after 'forget all networks' is "
                      "WC-2086: the profile was not actually cleared."))
        finally:
            if not ctx.dry_run:
                try:
                    repair = ctx.actions.configure_wifi(
                        targets, ssid=ctx.ssid,
                        upstream=getattr(ctx.upstream, "port", None) or "")
                    result.notes.append(
                        "Androids reconfigured afterwards so later rows still have "
                        "devices: " + repair.describe())
                except Exception as exc:
                    result.notes.append(
                        f"WARNING: could not reconfigure Android Wi-Fi afterwards "
                        f"({exc}). Do it by hand before the next run.")


CASES = [TC20(), TC21(), TC22(), TC23(), TC24(), TC25(), TC26(), TC27(), TC28()]
