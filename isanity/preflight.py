"""Pre-flight gate: decide whether the lab is fit to be tested.

A failure here is an ENV problem. It must stop the run with BLOCKED rather
than let testcases fail and look like product regressions.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import inventory as inventory_mod
from . import upstream as upstream_mod
from .errors import LabUnreachable


@dataclass
class Preflight:
    ok: bool = False
    blockers: list = field(default_factory=list)   # stop the run
    warnings: list = field(default_factory=list)   # worth saying, not fatal
    inventory: object = None
    upstream: object = None
    manager_build: str | None = None
    manager_version: str | None = None


def run(lf, cfg) -> Preflight:
    """Check reachability, inventory and upstream. Never changes lab state."""
    report = Preflight()

    # 1. Can we reach the manager at all?
    try:
        lf.ping()
    except LabUnreachable as exc:
        report.blockers.append(str(exc))
        return report

    # 2. Inventory
    inv = inventory_mod.build(lf, cfg)
    report.inventory = inv
    if inv.manager is not None:
        report.manager_version = inv.manager.sw_version
        report.manager_build = inv.manager.build_date

    if not inv.devices:
        report.blockers.append(
            "No devices in scope. Every device is phantom, excluded, or filtered "
            "out by devices.include_os. Check the rig is powered and enrolled."
        )

    # 3. Upstream
    try:
        report.upstream = upstream_mod.detect(lf, cfg, str(cfg.get("lab.manager")))
    except Exception as exc:                      # ConfigError and friends
        report.blockers.append(f"Upstream: {exc}")

    # 4. Advisory checks -------------------------------------------------
    if inv.pre_existing_phantom:
        names = ", ".join(d.label for d in inv.pre_existing_phantom[:6])
        more = "" if len(inv.pre_existing_phantom) <= 6 else f" (+{len(inv.pre_existing_phantom) - 6} more)"
        report.warnings.append(
            f"{len(inv.pre_existing_phantom)} device(s) already phantom before the "
            f"run; recorded as pre-existing, not counted as failures: {names}{more}"
        )

    # Agent build skew: devices older than the manager are a common cause of
    # odd behaviour, and it is exactly what the upgrade test rows check.
    if report.manager_version:
        stale = [d for d in inv.devices
                 if d.sw_version and d.sw_version.split()[0] != report.manager_version.split()[0]]
        if stale:
            report.warnings.append(
                f"{len(stale)} device(s) run an agent version different from the "
                f"manager ({report.manager_version.split()[0]}): "
                + ", ".join(f"{d.label}={d.sw_version}" for d in stale[:5])
            )

    if report.upstream is not None and not report.upstream.confident:
        report.warnings.append(
            f"Upstream auto-detection is not certain: {report.upstream.describe()}. "
            f"Set upstream.port explicitly if this is wrong."
        )

    ssid = cfg.get("network.ssid")
    if ssid:
        on_ssid = [d for d in inv.devices if d.on_ssid(ssid)]
        if not on_ssid:
            report.warnings.append(
                f"No device is currently on the target SSID {ssid!r}. That is fine "
                f"before a configuration test, but check the SSID is spelled right."
            )

    report.ok = not report.blockers
    return report
