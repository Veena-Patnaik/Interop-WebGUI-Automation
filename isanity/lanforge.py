"""Read-only LANforge REST wrapper (default port 8080).

This is the verification half of the suite. It never changes lab state, so it
is safe to poll as often as needed.
"""

from __future__ import annotations

from .httpclient import RestClient

# Column sets. Keep these explicit: asking for a column that does not exist
# makes LANforge return the full valid list, which RestClient surfaces as an
# ApiError -- a fast way to notice a schema change after a LANforge upgrade.
PORT_FIELDS = [
    "alias", "ip", "mask", "ssid", "signal", "channel", "mode",
    "dhcp (ms)", "4way time (us)", "down", "phantom", "port type",
]

RESOURCE_FIELDS = [
    "eid", "hostname", "device type", "sw version", "build date",
    "kernel", "phantom", "ctrl-ip", "app-id",
]


def _unwrap(payload: dict, *keys) -> list:
    """LANforge returns either a list of single-key dicts or one bare dict.

    Normalise both into [(key, record), ...].
    """
    for key in keys:
        if key in payload:
            blob = payload[key]
            break
    else:
        return []

    if isinstance(blob, dict):
        # Single result: the endpoint drops the list wrapper.
        if blob and all(isinstance(v, dict) for v in blob.values()):
            return list(blob.items())
        return []

    out = []
    for entry in blob or []:
        if isinstance(entry, dict):
            out.extend(entry.items())
    return out


class LanForge:
    """Read-only view of a LANforge manager."""

    def __init__(self, host: str, port: int = 8080, timeout: float = 15.0):
        self.client = RestClient(host, port, timeout)

    @property
    def base(self) -> str:
        return self.client.base

    # -- raw endpoints -----------------------------------------------------

    def ports(self, shelf: int = 1, fields=None) -> list:
        """Every interface on every resource: [(eid, record), ...]."""
        params = {"fields": ",".join(fields or PORT_FIELDS)}
        data = self.client.get_json(f"/ports/{shelf}/list", params)
        return _unwrap(data, "interfaces", "interface")

    def resources(self, shelf: int = 1, fields=None) -> list:
        """Every resource (the per-machine record): [(eid, record), ...]."""
        params = {"fields": ",".join(fields or RESOURCE_FIELDS)}
        data = self.client.get_json(f"/resource/{shelf}/list", params)
        return _unwrap(data, "resources", "resource")

    def adb(self) -> list:
        """Android/iOS devices as the Interop app reports them."""
        data = self.client.get_json("/adb")
        return _unwrap(data, "devices", "device")

    # -- diagnostics -------------------------------------------------------

    def available_columns(self, endpoint: str) -> list:
        """Ask the API which columns it supports, by deliberately asking wrong.

        LANforge answers HTTP 400 with the real list in error_list[1], as
        "existing columns: a, b, c". Returning the raw exception text made the
        command print a one-line error and look broken; the useful part was
        inside it all along.
        """
        import json as _json
        import re
        import urllib.error

        from .errors import ApiError

        body = ""
        try:
            self.client.get_json(endpoint, {"fields": "__probe_invalid__"})
            return []                     # accepted an invalid column
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", "replace")
            except Exception:
                body = ""
        except ApiError as exc:
            body = getattr(exc, "body", "") or str(exc)

        text = body
        try:
            payload = _json.loads(body)
            text = " ".join(str(x) for x in payload.get("error_list", [])) or body
        except (ValueError, AttributeError):
            pass

        m = re.search(r"existing columns:\s*(.+)", text, re.I | re.S)
        if not m:
            return []
        return [c.strip() for c in m.group(1).split(",") if c.strip()]

    def ping(self) -> bool:
        """Cheap reachability check. Raises LabUnreachable if the manager is down."""
        self.client.get_json("/resource/1/1", {"fields": "eid"})
        return True

    def cli(self, command: str, payload: dict, dry_run: bool = True) -> tuple:
        """POST a LANforge CLI command as JSON: /cli-json/<command>.

        This is the only write path in this module, and it is how device
        reboot is driven -- the Interop WebGUI has no reboot route; its
        button calls the LANforge CLI (reboot_os) underneath.

        Returns (status, body). dry_run=True sends nothing.
        """
        import json as _json
        import urllib.error
        import urllib.request
        url = f"{self.base}/cli-json/{command}"
        if dry_run:
            return None, f"dry run -- would POST {payload} to {url}"
        data = _json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=data,
            headers={"Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.client.timeout) as resp:
                return getattr(resp, "status", resp.code), resp.read().decode(
                    "utf-8", errors="replace")[:500]
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", errors="replace")[:500]
