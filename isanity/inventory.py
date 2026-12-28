"""Build one unified device list out of three LANforge endpoints.

  /resource  -> identity: OS, hostname, agent version, build date
  /ports     -> connectivity: ip, ssid, signal, dhcp timing
  /adb       -> Android/iOS extras: model, OS release, app id, device-side SSID

Everything is joined on the resource id ("1.30"). Exclusions are applied here,
once, so no test ever has to remember them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .model import Device, normalise_os, normalise_signal

# Interfaces that are never the device's Wi-Fi station under test.
_NON_STATION = ("wiphy", "eth", "enp", "hci", "lo", "bond", "br", "vap", "moni")


def _resource_of(eid: str) -> str:
    """'1.30.wlan0' -> '1.30'   |   '1.1.00008030-...' -> '1.1'"""
    parts = str(eid).split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 else str(eid)


def _is_station(alias: str) -> bool:
    """True for a device's Wi-Fi interface (wlan0, en0, wlp2s0 ...)."""
    a = (alias or "").lower()
    if not a:
        return False
    if a.startswith("wiphy"):
        return False
    if a.startswith("wlan") or a.startswith("wlp") or a.startswith("wlx"):
        return True
    if a.startswith("en") and not a.startswith("enp") and not a.startswith("eno"):
        return True          # macOS en0 / en1
    return False


def _best_station(records: list) -> tuple | None:
    """Pick the most meaningful station interface for a device.

    Prefer one that actually holds an IP; fall back to the first station.
    """
    stations = [(eid, r) for eid, r in records if _is_station(r.get("alias"))]
    if not stations:
        return None
    with_ip = [s for s in stations if str(s[1].get("ip") or "0.0.0.0") != "0.0.0.0"]
    return (with_ip or stations)[0]


@dataclass
class Inventory:
    """The devices this run will act on, plus what was left out and why."""

    devices: list = field(default_factory=list)       # in scope
    excluded: list = field(default_factory=list)      # (Device, reason)
    pre_existing_phantom: list = field(default_factory=list)
    manager: Device | None = None

    def by_os(self, *names) -> list:
        wanted = {normalise_os(n) for n in names}
        return [d for d in self.devices if d.os in wanted]

    def os_counts(self) -> dict:
        counts = {}
        for d in self.devices:
            counts[d.os] = counts.get(d.os, 0) + 1
        return dict(sorted(counts.items()))

    @property
    def online(self) -> list:
        return [d for d in self.devices if d.online]


def build(lf, cfg) -> Inventory:
    """Fetch all three endpoints and merge them into an Inventory."""
    ports = lf.ports()
    resources = lf.resources()
    adb = lf.adb()

    devices: dict[str, Device] = {}

    # 1. Identity from /resource -----------------------------------------
    for eid, rec in resources:
        if not isinstance(rec, dict):
            continue
        rid = str(rec.get("eid") or eid)
        phantom = bool(rec.get("phantom"))
        hostname = (rec.get("hostname") or "").strip()
        # Phantom slots with no hostname are empty resource ids, not devices.
        if phantom and not hostname:
            continue
        devices[rid] = Device(
            resource_id=rid,
            name=hostname,
            hostname=hostname,
            os=normalise_os(rec.get("device type")),
            is_interop_client="/" in str(rec.get("device type") or ""),
            phantom=phantom,
            sw_version=(rec.get("sw version") or "").strip() or None,
            build_date=(rec.get("build date") or "").strip() or None,
            sources=["resource"],
        )

    # 2. Connectivity from /ports ----------------------------------------
    grouped: dict[str, list] = {}
    for eid, rec in ports:
        if isinstance(rec, dict):
            grouped.setdefault(_resource_of(eid), []).append((eid, rec))

    for rid, records in grouped.items():
        dev = devices.get(rid)
        if dev is None:
            continue
        chosen = _best_station(records)
        if chosen is None:
            continue
        eid, rec = chosen
        dev.port = eid
        dev.ip = (rec.get("ip") or "").strip() or None
        dev.ssid = (rec.get("ssid") or "").strip() or None
        dev.signal = normalise_signal(rec.get("signal"))
        dev.channel = str(rec.get("channel") or "").strip() or None
        dev.down = bool(rec.get("down"))
        dev.station_down = bool(rec.get("phantom")) or bool(rec.get("down"))
        for src, dst in (("dhcp (ms)", "dhcp_ms"), ("4way time (us)", "assoc_us")):
            try:
                setattr(dev, dst, int(rec.get(src)))
            except (TypeError, ValueError):
                pass
        dev.sources.append("ports")

    # 3. Android / iOS extras from /adb ----------------------------------
    for key, rec in adb:
        if not isinstance(rec, dict):
            continue
        rid = str(rec.get("resource-id") or "").strip()
        dev = devices.get(rid)
        if dev is None:
            # Device is enrolled in the Interop app but has no live resource:
            # keep it, flagged phantom, so it is reported rather than silently lost.
            dev = Device(
                resource_id=rid or key,
                phantom=bool(str(rec.get("phantom")).lower() == "true"),
                sources=[],
            )
            devices[dev.resource_id] = dev
        dev.adb_key = key
        dev.name = dev.name or (rec.get("user-name") or "").strip()
        dev.os = normalise_os(rec.get("device-type")) if rec.get("device-type") else dev.os
        dev.model = (rec.get("model") or "").strip() or None
        dev.release = (rec.get("release") or "").strip() or None
        dev.app_id = (rec.get("app-id") or "").strip() or None
        dev.adb_ssid = (rec.get("ssid_rpt") or "").strip() or None
        if str(rec.get("phantom")).lower() == "true":
            dev.phantom = True
        if dev.signal is None:
            dev.signal = normalise_signal(rec.get("rssi"))
        dev.freq = str(rec.get("freq") or "").strip() or None
        dev.sources.append("adb")

    # 4. Apply scope rules -------------------------------------------------
    inv = Inventory()
    manager_rid = cfg.get("lab.manager_resource", "1.1")
    include_os = {normalise_os(o) for o in cfg.get("devices.include_os", [])}
    skip_ids = {str(x) for x in cfg.get("devices.exclude_resource_ids", [])}
    skip_names = {str(x).lower() for x in cfg.get("devices.exclude_names", [])}

    for rid, dev in sorted(devices.items(), key=lambda kv: _sort_key(kv[0])):
        if rid == manager_rid:
            inv.manager = dev
            continue
        if rid in skip_ids:
            inv.excluded.append((dev, f"resource id {rid} excluded by config"))
            continue
        if dev.label.lower() in skip_names:
            inv.excluded.append((dev, f"name {dev.label!r} excluded by config"))
            continue
        if include_os and dev.os not in include_os:
            inv.excluded.append((dev, f"OS {dev.os!r} not in scope"))
            continue
        if dev.phantom:
            # Down before we started: recorded, never counted as a failure.
            inv.pre_existing_phantom.append(dev)
            continue
        inv.devices.append(dev)

    return inv


def _sort_key(rid: str):
    try:
        return tuple(int(p) for p in str(rid).split("."))
    except ValueError:
        return (9999, str(rid))
