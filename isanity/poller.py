"""Timeline polling.

Everything the suite asserts is verified by re-reading LANforge REST, never by
trusting the WebGUI's HTTP 200. The WebGUI answers as soon as it has queued the
work; the device may take another 60 seconds to actually associate, or never
get there at all.

Two reasons this polls rather than taking one snapshot after a sleep:

  * a real lab churns. A device seen on the right SSID at t+5s can be on
    '<unknown ssid>' at t+65s. A single late snapshot cannot tell "never
    connected" from "connected then dropped"; a timeline can, and reports
    both.
  * per-device first-success times are the actual evidence for a tracker row
    like "connects within 120 s" -- they go straight into the report.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import inventory as inventory_mod


@dataclass
class DeviceTimeline:
    """What one device did across the poll window."""

    resource_id: str
    label: str
    os: str
    first_ok_s: float | None = None    # seconds after t0 it first satisfied us
    ok_at_end: bool = False
    flapped: bool = False              # was good, then went bad again
    samples: int = 0
    last_reason: str = ""
    last_ip: str | None = None
    last_ssid: str | None = None

    @property
    def ok(self) -> bool:
        """Succeeded and was still good when we stopped looking."""
        return self.first_ok_s is not None and self.ok_at_end

    def describe(self) -> str:
        if self.ok and not self.flapped:
            return f"ok in {self.first_ok_s:.0f}s (ip {self.last_ip})"
        if self.ok and self.flapped:
            return f"ok in {self.first_ok_s:.0f}s but flapped during the window"
        if self.first_ok_s is not None:
            return (f"reached the target at {self.first_ok_s:.0f}s then lost it "
                    f"-- {self.last_reason}")
        return f"never reached the target -- {self.last_reason}"


@dataclass
class PollRun:
    """The whole poll window."""

    timelines: dict = field(default_factory=dict)   # resource_id -> DeviceTimeline
    elapsed_s: float = 0.0
    polls: int = 0
    timed_out: bool = False

    @property
    def good(self) -> list:
        return [t for t in self.timelines.values() if t.ok]

    @property
    def bad(self) -> list:
        return [t for t in self.timelines.values() if not t.ok]

    def summary(self) -> str:
        return (f"{len(self.good)}/{len(self.timelines)} device(s) satisfied the "
                f"condition within {self.elapsed_s:.0f}s ({self.polls} polls)")

    def detail_lines(self) -> list:
        return [f"{t.label} ({t.os}, {t.resource_id}): {t.describe()}"
                for t in sorted(self.timelines.values(), key=lambda x: x.label)]


def wait_for(lf, cfg, watched, predicate, timeout_s, interval_s=None,
             settle_s=0.0, require_all=True, key=None):
    """Poll LANforge until every watched device satisfies `predicate`.

    watched      devices to track, from the inventory taken before the action
    predicate    fn(fresh_device) -> (ok: bool, reason: str)
    settle_s     keep polling this long after everyone is good, to catch a
                 device that associates and then immediately drops
    require_all  stop early only when ALL are good; False stops on the first
    key          how to re-find a device in each fresh inventory. Defaults to
                 the resource id, but LANforge REISSUES the resource id when
                 an Android's Interop app restarts (observed: 21DN4608 moved
                 1.10 -> 1.32 across a stop/start). Any row that restarts the
                 app must key on the ADB serial instead, or every device looks
                 like it vanished.

    Returns a PollRun. Devices that vanish from the inventory entirely (a
    reboot, say) are reported against their last known state rather than
    silently dropped.
    """
    interval_s = interval_s or float(cfg.get("criteria.poll_interval_s", 5))
    key = key or (lambda d: d.resource_id)
    watched = list(watched)
    run = PollRun()
    for dev in watched:
        run.timelines[key(dev)] = DeviceTimeline(
            resource_id=dev.resource_id, label=dev.label, os=dev.os,
            last_reason="not polled yet")

    t0 = time.time()
    all_good_since = None

    while True:
        elapsed = time.time() - t0
        try:
            fresh = inventory_mod.build(lf, cfg)
            by_id = {key(d): d for d in fresh.devices}
            # A device that went phantom leaves `devices`; look in the other
            # two buckets too, so we can say *why* it disappeared rather than
            # just reporting it missing.
            for dev, _reason in fresh.excluded:
                by_id.setdefault(key(dev), dev)
            for dev in fresh.pre_existing_phantom:
                by_id.setdefault(key(dev), dev)
        except Exception as exc:                      # lab blipped mid-poll
            by_id = {}
            for tl in run.timelines.values():
                tl.last_reason = f"inventory read failed: {exc}"

        run.polls += 1
        everyone_ok = True

        for dev in watched:
            tl = run.timelines[key(dev)]
            current = by_id.get(key(dev))
            if current is None:
                ok, reason = False, "no longer present in the LANforge inventory"
            else:
                ok, reason = predicate(current)
                tl.last_ip, tl.last_ssid = current.ip, current.ssid
                if current.resource_id != tl.resource_id:
                    # Not an error: the app restarted and LANforge renumbered it.
                    tl.resource_id = current.resource_id
            tl.samples += 1
            tl.last_reason = reason
            if ok:
                if tl.first_ok_s is None:
                    tl.first_ok_s = elapsed
                tl.ok_at_end = True
            else:
                if tl.first_ok_s is not None:
                    tl.flapped = True
                tl.ok_at_end = False
                everyone_ok = False

        if everyone_ok and (require_all or run.good):
            if all_good_since is None:
                all_good_since = time.time()
            if time.time() - all_good_since >= settle_s:
                break
        else:
            all_good_since = None

        if time.time() - t0 >= timeout_s:
            run.timed_out = True
            break
        time.sleep(interval_s)

    run.elapsed_s = time.time() - t0
    return run


# -- ready-made predicates -------------------------------------------------

def connected_to(ssid, invalid_prefixes=None):
    """On the expected SSID with a real IPv4 lease. The suite-wide criterion."""
    def _p(dev):
        if dev.phantom:
            return False, "phantom (not checked in to the manager)"
        if not dev.on_ssid(ssid):
            seen = dev.ssid or dev.adb_ssid or "<none>"
            return False, f"on SSID {seen!r}, expected {ssid!r}"
        if not dev.has_valid_ip(invalid_prefixes or ("0.0.0.0", "169.254.")):
            return False, f"on the right SSID but no valid IPv4 (got {dev.ip or '<none>'})"
        return True, f"on {ssid} with {dev.ip}"
    return _p


def disconnected():
    """Wi-Fi is off: no association and no usable lease."""
    def _p(dev):
        has_ssid = bool((dev.ssid or "").strip()) and dev.ssid != "<unknown ssid>"
        if dev.phantom:
            return True, "phantom -- consistent with Wi-Fi being off"
        if has_ssid and dev.has_valid_ip():
            return False, f"still associated to {dev.ssid} with {dev.ip}"
        return True, "not associated / no lease"
    return _p


def present():
    """Back on the manager at all -- used after a reboot."""
    def _p(dev):
        if dev.phantom:
            return False, "still phantom (has not checked back in)"
        return True, "checked in to the manager"
    return _p


def went_down_and_came_back(seen_down):
    """Reboot's real criterion: the device left, then checked back in.

    `present()` is wrong for a reboot. A device that has not started going
    down yet reads as present on the first poll, so it scores "ok in 0s" and
    is then marked as having flapped when it actually reboots -- a correct
    reboot reported as instability. This predicate only accepts a device once
    it has been seen absent at least once.

    seen_down is a set the caller owns, so the state survives across polls.
    """
    def _p(dev):
        ident = dev.resource_id
        if dev.phantom:
            seen_down.add(ident)
            return False, "down (rebooting)"
        if ident not in seen_down:
            return False, "still up -- has not started rebooting yet"
        return True, "went down and checked back in"
    return _p
