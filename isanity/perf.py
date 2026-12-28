"""The performance-test lane: tracker rows 29 to 32.

These rows do not work like the configuration and control rows. They hand a
job to the WebGUI's scheduler, which runs a LANforge script for minutes, then
produce a report. So the lane is: gate -> submit -> poll -> collect.

Contract, read out of the WebGUI's own JavaScript:

    POST /test_scheduler/              form-encoded
        test_values             JSON string, shape depends on test_type
        globalobj               the LANforge manager IP
        test_type               wifi_capacity_test | videotraffic |
                                mixed_traffic_test | youtube_streaming_test | ...
        mydatajson              JSON string: the device selection
        array_of_instancenames  JSON string
        csrfmiddlewaretoken
    GET  /is_test_running               -> {"is_test_running": bool}
    GET  /getrunning_instancenames/     -> [] when idle
    GET  /getruntimedata/?ip=&chartname= -> {"test_type":..., "logs":..., ...}
    GET  /get_script_logs/<instance>        -> {"logs": "..."}
    GET  /get_script_error_logs/<instance>  -> {"logs": "..."}
    GET  /check_ip/?ip=<manager>        -> {"flag": "true"|"false", "expiryDate":...}

TWO GATES, both of which the WebGUI itself enforces before it will start a
test. The suite honours them rather than firing blind:

  1. LICENSE. /check_ip/ must report flag 'true' with a future expiry. The
     UI's checkLicenseByJson() refuses to start otherwise. A lab without a
     license is an ENVIRONMENT problem -- these rows report BLOCKED, never
     FAIL, because nothing about the product was exercised.
  2. IDLE. /getrunning_instancenames/ must be empty. The scheduler runs one
     test at a time; submitting on top of a running one corrupts both.
"""

from __future__ import annotations

import datetime
import json
import re
import time

from .actions import device_ids
from .errors import ApiError

# tracker row -> the scheduler's test_type token
TEST_TYPES = {
    "throughput": "wifi_capacity_test",
    "video": "videotraffic",
    "mixed": "mixed_traffic_test",
    "youtube": "youtube_streaming_test",
}


class LicenseState:
    def __init__(self, flag, expiry, raw):
        self.flag = flag
        self.expiry = expiry
        self.raw = raw

    @property
    def valid(self) -> bool:
        if str(self.flag).lower() != "true":
            return False
        if not self.expiry:
            return False
        try:
            when = datetime.datetime.fromisoformat(str(self.expiry).replace("Z", ""))
        except ValueError:
            return False
        return when > datetime.datetime.now()

    def describe(self) -> str:
        if self.valid:
            return f"licensed until {self.expiry}"
        if str(self.flag).lower() != "true":
            return (f"no Interop test license for this manager "
                    f"(check_ip flag={self.flag!r})")
        return f"license expired or has no expiry date ({self.expiry!r})"


def check_license(gui, manager_ip) -> LicenseState:
    """Read-only. Mirrors the UI's own pre-test licence gate."""
    status, body, _ = gui.get(f"/check_ip/?ip={manager_ip}")
    if status >= 400:
        return LicenseState(None, None, f"HTTP {status}")
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return LicenseState(None, None, body[:200])
    return LicenseState(data.get("flag"), data.get("expiryDate"), data)


def scheduler_idle(gui) -> tuple:
    """(idle: bool, running: list). The UI refuses to queue onto a busy scheduler."""
    try:
        status, body, _ = gui.get("/getrunning_instancenames/")
        running = json.loads(body) if status < 400 else []
    except (json.JSONDecodeError, ApiError):
        running = []
    return (not running), running


def is_running(gui) -> bool:
    try:
        status, body, _ = gui.get("/is_test_running")
        return bool(json.loads(body).get("is_test_running")) if status < 400 else False
    except (json.JSONDecodeError, ApiError, AttributeError):
        return False


# -- device selection -------------------------------------------------------

def _entry(dev, upstream_ip=""):
    """One device as the WebGUI's device-card JSON describes it."""
    resource = str(dev.resource_id)
    return {
        "name": dev.adb_key or dev.resource_id,
        "resource": resource,
        "resource-id": resource,
        "parentelement": (dev.port or "").split(".")[-1] or "wlan0",
        "app_status": "running" if dev.online else "stopped",
        "phantom": bool(dev.phantom),
        "ssid": dev.ssid or dev.adb_ssid or "",
        "ip": dev.ip or "",
        "signal": f"{dev.signal} dBm" if dev.signal is not None else "",
        "channel": dev.channel or "",
        "device-type": dev.os.capitalize(),
        "model": dev.model or "",
        "release": dev.release or "",
        "user-name": dev.name or "",
        "verbosename": dev.name or "",
        "ctrl-ip": upstream_ip or "",
    }


def mydatajson(devices, upstream_ip="") -> dict:
    """Rebuild the WebGUI's device-selection structure from our own inventory.

    /getphonedata/ only returns serial->name, so the full structure has to be
    assembled here. Keys match what the scheduler expects:
    {"android": [...], "iphone": [...], "other": [...], "iot": []}
    """
    out = {"android": [], "iphone": [], "other": [], "iot": []}
    for dev in devices:
        key = dev.adb_key or dev.resource_id
        bucket = {"android": "android", "ios": "iphone"}.get(dev.os, "other")
        out[bucket].append({key: _entry(dev, upstream_ip)})
    return out


def selection(devices) -> tuple:
    """(resource_a, port_a, skipped) in the comma-joined form the forms use.

    The UI builds these by stripping the shelf from '1.30' and pairing it with
    the bare interface name, so '1.30' + '1.30.wlan0' -> '30' + 'wlan0'.
    """
    resources, ports, skipped = [], [], []
    for dev in devices:
        _serial, resource = device_ids(dev)
        if resource is None:
            skipped.append((dev.label, "no LANforge resource id"))
            continue
        iface = (dev.port or "").split(".")[-1]
        if not iface:
            skipped.append((dev.label, "no Wi-Fi interface known"))
            continue
        resources.append(resource)
        ports.append(iface)
    return ",".join(resources), ",".join(ports), skipped


# -- payload builders -------------------------------------------------------

def _common(cfg, instance, upstream_port):
    return {
        "instancename": instance,
        "ssid": cfg.require("network.ssid"),
        "encryption": cfg.get("network.security", "wpa2-personal"),
        "password": cfg.get("network.password", ""),
        "upstream": (upstream_port or "").split(".")[-1],
    }


def throughput_values(cfg, instance, devices, upstream_port, duration_min,
                      rate_mbps=10, direction="wc_download", traffic="lf_tcp",
                      load_type="wc_per_client_load"):
    """Tracker row 29: TCP download at N Mbps per client."""
    resource_a, port_a, skipped = selection(devices)
    bps = int(float(rate_mbps) * 1000 * 1000)
    values = _common(cfg, instance, upstream_port)
    values.update({
        "duration": int(float(duration_min) * 60),
        "incremental": "no increment",
        "resource_a": resource_a,
        "resource_b": "1",
        "port_a": port_a,
        "port_b": upstream_port,
        "operation": "parallel",
        "traffictype": traffic,
        "trafficdirection": direction,
        "min_packet": "-1",
        "load_type": load_type,
        "get_testhouse_heatmap": False,
    })
    if direction == "wc_download":
        values.update({"downloadrate": bps, "uploadrate": "2560",
                       "total_download": str(rate_mbps), "total_upload": "2560"})
    elif direction == "wc_upload":
        values.update({"uploadrate": bps, "downloadrate": "2560",
                       "total_upload": str(rate_mbps), "total_download": "2560"})
    else:
        values.update({"uploadrate": bps, "downloadrate": bps,
                       "total_upload": str(rate_mbps), "total_download": str(rate_mbps)})
    return values, skipped


def video_values(cfg, instance, devices, upstream_port, duration_min,
                 media_source="1", media_quality="2", url="", count="1"):
    """Tracker row 30: video streaming traffic from online media sources."""
    resource_a, port_a, skipped = selection(devices)
    values = _common(cfg, instance, upstream_port)
    values.update({
        "resource_a": resource_a, "port_a": port_a, "resource_b": "1",
        "duration": int(float(duration_min) * 60),
        "type": media_source, "media_source": media_source,
        "media_quality": media_quality,
        "url": url or cfg.get("performance.video.url", "") or "",
        "timeout": cfg.get("performance.video.timeout_s", 60),
        "request_rate": cfg.get("performance.video.request_rate", 1),
        "requiredcount": count, "proxy_auth_type": "",
        "incremental": "no increment", "do_bandsteering": False,
        "robot_wait_duration": 1, "from_robo_test": False,
        "get_testhouse_heatmap": False,
    })
    return values, skipped


def mixed_values(cfg, instance, devices, upstream_port, duration_min,
                 ping_target=""):
    """Tracker row 31: HTTP + FTP + QoS + Multicast + Ping, run in parallel."""
    resource_a, port_a, skipped = selection(devices)
    seconds = int(float(duration_min) * 60)
    perf = dict(cfg.get("performance.mixed") or {})
    values = _common(cfg, instance, upstream_port)
    values.update({
        "resource_a": resource_a, "port_a": port_a,
        "resource_b": "1", "port_b": upstream_port,
        "operation": "parallel", "execution_type": "parallel",
        "incremental": "no increment",
        "test_duration": seconds,
        "traffictype": perf.get("traffic_type", "lf_tcp"),
        "trafficdirection": perf.get("direction", "mt_download"),
        "uploadrate": "0",
        "downloadrate": int(float(perf.get("rate_mbps", 10)) * 1000 * 1000),
        "qos_tos": perf.get("qos_tos", "BK,BE,VI,VO"),
        "qos_duration": seconds,
        "ftp_duration": seconds, "file_size_ftp": f"{perf.get('ftp_size_mb', 10)}MB",
        "http_duration": seconds, "file_size_http": f"{perf.get('http_size_mb', 10)}MB",
        "multicast_duration": seconds, "mc_tos": perf.get("qos_tos", "BK,BE,VI,VO"),
        "mc_downloadrate": int(float(perf.get("mc_rate_mbps", 1)) * 1000 * 1000),
        "ping_duration": seconds,
        "ping_interval": perf.get("ping_interval_s", 1),
        "ping_target": ping_target or perf.get("ping_target", ""),
        "ping_checked": True, "qos_checked": True, "ftp_checked": True,
        "http_checked": True, "multicast_checked": True,
        "get_testhouse_heatmap": False,
    })
    return values, skipped


def youtube_values(cfg, instance, devices, upstream_port, duration_min,
                   url="", resolution="auto"):
    """Tracker row 32: YouTube streaming across supported OSes."""
    resource_a, port_a, skipped = selection(devices)
    values = _common(cfg, instance, upstream_port)
    values.update({
        "resource_a": resource_a, "port_a": port_a, "resource_b": "1",
        "duration": int(float(duration_min) * 60),
        "url": url or cfg.get("performance.youtube.url", ""),
        "res": resolution, "yt_upstream_ip": "",
        "robot_wait_duration": 1, "robo_test": False,
        "do_bandsteering": False,
        "measurement_mode": cfg.get("performance.youtube.mode", "once"),
        "no_of_devices": len(port_a.split(",")) if port_a else 0,
        "get_testhouse_heatmap": False,
    })
    return values, skipped


BUILDERS = {
    "wifi_capacity_test": throughput_values,
    "videotraffic": video_values,
    "mixed_traffic_test": mixed_values,
    "youtube_streaming_test": youtube_values,
}


# -- submit and watch -------------------------------------------------------

def instance_name(prefix, row) -> str:
    """The UI rejects spaces, hyphens and reused names, so build a safe one."""
    stamp = datetime.datetime.now().strftime("%d%H%M%S")
    name = f"{prefix}{row}_{stamp}"
    return re.sub(r"[^A-Za-z0-9_]", "", name)


def submit(gui, manager_ip, test_type, values, devices, instance,
           upstream_ip="", dry_run=True):
    """POST the job. Returns (ok, detail, payload)."""
    payload = {
        "test_values": json.dumps(values),
        "globalobj": manager_ip,
        "test_type": test_type,
        "mydatajson": json.dumps(mydatajson(devices, upstream_ip)),
        "array_of_instancenames": json.dumps([instance]),
    }
    if dry_run:
        return True, "dry run -- nothing submitted", payload
    status, body, _ = gui.post("/test_scheduler/", payload, referer="/interop_ui_1/")
    if status >= 400:
        return False, f"scheduler returned HTTP {status}: {body[:200]}", payload
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return True, f"HTTP {status} (non-JSON body: {body[:120]})", payload
    if isinstance(data, dict) and data.get("context"):
        # The UI alert()s this string; it is the scheduler's refusal reason.
        return False, f"scheduler refused: {data['context']}", payload
    return True, f"accepted, starttime={data.get('starttime') if isinstance(data, dict) else '?'}", payload


def wait_for_completion(gui, instance, timeout_s, interval_s=10):
    """Poll until the scheduler goes idle. Returns (finished, seconds, saw_start)."""
    t0 = time.time()
    saw_start = False
    while time.time() - t0 < timeout_s:
        running = is_running(gui)
        if running:
            saw_start = True
        elif saw_start:
            return True, time.time() - t0, True
        time.sleep(interval_s)
    return False, time.time() - t0, saw_start


def logs(gui, instance) -> tuple:
    """(stdout, stderr) for an instance, best effort."""
    out = []
    for path in (f"/get_script_logs/{instance}", f"/get_script_error_logs/{instance}"):
        try:
            status, body, _ = gui.get(path)
            out.append(json.loads(body).get("logs", "") if status < 400 else "")
        except (json.JSONDecodeError, ApiError, AttributeError):
            out.append("")
    return out[0], out[1]


def runtime_data(gui, manager_ip, instance) -> dict:
    try:
        status, body, _ = gui.get(
            f"/getruntimedata/?ip={manager_ip}&chartname={instance}")
        return json.loads(body) if status < 400 else {}
    except (json.JSONDecodeError, ApiError):
        return {}
