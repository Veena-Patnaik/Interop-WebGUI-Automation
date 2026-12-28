"""The action layer: things that change lab state.

Endpoint contracts were read out of the WebGUI's own JavaScript at
/interop_ui_1/. They are recorded here so nobody has to re-derive them.

    POST /configure_wifi/      JSON  settings + {serial: [resource, username]}
    POST /start_app/           JSON  {serial: resource, ..., lanforge_ip}
    POST /stop_app/            form  {serial: resource, ..., lanforge_ip}
    POST /toggle_wifi/         JSON  {phone_data, laptop_data, iphone_data}
    POST /clear_wifi_profiles/ form  {serial: resource, ..., lanforge_ip}
    POST /post_ip/             JSON  point the WebGUI at a LANforge manager
    GET  /get_upstream_ports/?lanforge_ip=...   read-only

Device reboot does not go through the WebGUI; it is a LANforge CLI call
(reboot_os), which is why no /reboot/ route exists here.

SAFETY
------
Every method is a no-op unless the Actions object was built with
dry_run=False. The default is dry_run=True so that importing or wiring this
module can never change the lab by accident. Each call returns an ActionResult
describing exactly what was (or would be) sent.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .errors import ApiError, ConfigError

# The Configure Wi-Fi dialog posts a wire code, not the label it shows.
# Sending the label gets an HTTP 500 out of the Django view --
# "local variable 'enc' referenced before assignment" at views.py:7728 --
# because its if/elif chain never matches, so `enc` is never bound. Config
# files stay human-readable; the translation happens here.
ENCRYPTION_WIRE = {
    "open": "open",
    "owe": "owe",
    "owe-advanced": "owe_advanced",
    "wpa-personal": "psk",
    "wpa2-personal": "psk2",
    "wpa2-wpa3-personal": "psk2|psk3",
    "wpa3-personal": "psk3",
    "wpa-enterprise": "wpa",
    "wpa2-enterprise": "wpa2",
    "wpa3-enterprise": "wpa3",
}
# Values the dialog itself emits, accepted unchanged.
_WIRE_VALUES = set(ENCRYPTION_WIRE.values()) | {"sae", "NA"}


def encryption_code(value) -> str:
    """Translate a security name to the code the WebGUI expects.

    Refuses an unknown value outright rather than posting it and getting an
    opaque 500 back -- an unreadable server error is the worst possible way
    for a typo in a lab profile to show up.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    if text in _WIRE_VALUES:
        return text
    key = text.lower().replace("_", "-").replace(" ", "")
    if key in ENCRYPTION_WIRE:
        return ENCRYPTION_WIRE[key]
    raise ConfigError(
        f"Unknown security mode {value!r}.\n"
        f"  Use one of: {', '.join(sorted(ENCRYPTION_WIRE))}\n"
        f"  (or a raw WebGUI code: {', '.join(sorted(_WIRE_VALUES))})")


@dataclass
class ActionResult:
    name: str
    endpoint: str
    payload: dict
    dry_run: bool
    status: int | None = None
    body: str = ""
    targets: list = field(default_factory=list)
    skipped: list = field(default_factory=list)   # (label, reason)
    error: str = ""      # the server-side exception, pulled out of a 500 page

    @property
    def ok(self) -> bool:
        return self.dry_run or (self.status is not None and self.status < 400)

    def describe(self) -> str:
        what = "WOULD SEND" if self.dry_run else f"HTTP {self.status}"
        if self.error:
            what += f" [{self.error}]"
        note = f"  (skipped {len(self.skipped)}: " + \
               ", ".join(f"{n} - {r}" for n, r in self.skipped) + ")" if self.skipped else ""
        return (f"{self.name}: {what} -> {self.endpoint} "
                f"for {len(self.targets)} device(s){note}")


def django_error(body: str) -> str:
    """Pull 'ExceptionType: message at file:line' out of a Django debug page.

    A 500 here is nearly always actionable -- either a bad field in our
    payload or a genuine unhandled case in the view -- but only if someone
    can read it. Burying it in an HTML blob wastes the most useful thing the
    server told us.
    """
    import html as _html
    import re as _re
    if not body or "<!DOCTYPE html>" not in body[:200]:
        return ""
    kind = _re.search(r'<title>\s*([^<\n]+?)\s*\n?\s*at ', body)
    value = _re.search(r'<pre class="exception_value">(.*?)</pre>', body, _re.S)
    where = _re.search(r'Exception Location:</th>\s*<td>(.*?)</td>', body, _re.S)
    bits = []
    if kind:
        bits.append(_html.unescape(kind.group(1)).strip())
    if value:
        bits.append(_html.unescape(_re.sub("<[^>]+>", "", value.group(1))).strip())
    out = ": ".join(b for b in bits if b)
    if where:
        out += " at " + _html.unescape(
            _re.sub("<[^>]+>", "", where.group(1))).strip()
    return out[:300]


def upstream_ip_of(upstream) -> str:
    """An upstream given as a bare IP is usable as server_ip; a port id is not."""
    text = str(upstream or "").strip()
    if not text:
        return ""
    parts = text.split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        return text
    return ""


def adb_serial(adb_key: str) -> str:
    """'1.1.BYEQ6LSCDQOVO7GE' -> 'BYEQ6LSCDQOVO7GE'.

    Note the middle segment of an /adb key is a constant 1, NOT the resource.
    The real resource lives in the separate 'resource-id' field; reading it
    out of the key yields '1' for every device and silently targets the
    manager instead.
    """
    parts = str(adb_key).split(".", 2)
    if len(parts) < 3:
        raise ApiError(f"Cannot parse ADB key {adb_key!r}; expected shelf.1.serial")
    return parts[2]


def device_ids(dev) -> tuple:
    """(serial, resource) for a device, or (serial, None) if untargetable.

    resource comes from resource-id ('1.30' -> '30') and must be numeric. A
    device enrolled in the Interop app but with no LANforge resource cannot be
    acted on at all.
    """
    serial = adb_serial(dev.adb_key) if dev.adb_key else dev.resource_id
    resource = str(dev.resource_id).split(".")[-1]
    if not resource.isdigit():
        return serial, None
    return serial, resource


class Actions:
    """Interop WebGUI actions. Construct with dry_run=False to actually act."""

    def __init__(self, gui, cfg, dry_run: bool = True):
        self.gui = gui
        self.cfg = cfg
        self.dry_run = bool(dry_run)
        self.lanforge_ip = str(cfg.require("lab.manager"))

    # -- helpers -----------------------------------------------------------

    def _send(self, name, endpoint, payload, targets, as_json=True) -> ActionResult:
        result = ActionResult(name=name, endpoint=endpoint, payload=payload,
                              dry_run=self.dry_run, targets=list(targets))
        if self.dry_run:
            return result
        if as_json:
            status, body, _ = self._post_json(endpoint, payload)
        else:
            status, body, _ = self.gui.post(endpoint, payload, referer="/interop_ui_1/")
        result.status, result.body = status, body[:20000]
        if status >= 400:
            result.error = django_error(body)
        return result

    def _post_json(self, endpoint, payload):
        """POST a JSON body, as the WebGUI does for most actions."""
        import urllib.request
        token = self.gui.csrf_token or self.gui.fetch_csrf("/interop_ui_1/")
        data = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "X-CSRFToken": token or "",
            "Referer": self.gui.url("/interop_ui_1/"),
            "Accept": "application/json, text/plain, */*",
        }
        req = urllib.request.Request(self.gui.url(endpoint), data=data, headers=headers)
        resp = self.gui._open(req)
        body = resp.read().decode("utf-8", errors="replace")
        return getattr(resp, "status", resp.code), body, resp.geturl()

    @staticmethod
    def _android_map(devices) -> tuple:
        """({serial: resource}, targeted, skipped) for Android devices."""
        out, targeted, skipped = {}, [], []
        for dev in devices:
            if dev.os != "android" or not dev.adb_key:
                continue
            serial, resource = device_ids(dev)
            if resource is None:
                skipped.append((dev.label, "no LANforge resource id"))
                continue
            out[serial] = resource
            targeted.append(dev.label)
        return out, targeted, skipped

    # -- read-only ---------------------------------------------------------

    def upstream_ports(self) -> list:
        """The WebGUI's own upstream list. Read-only; safe to call any time."""
        status, body, _ = self.gui.get(
            f"/get_upstream_ports/?lanforge_ip={self.lanforge_ip}")
        if status >= 400:
            raise ApiError(f"get_upstream_ports returned HTTP {status}")
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            return [line for line in body.splitlines() if line.strip()][:40]

    def point_at_manager(self) -> ActionResult:
        """Point the WebGUI at the LANforge manager (the 'Connect' button)."""
        return self._send("point_at_manager", "/post_ip/",
                          {"ip": self.lanforge_ip}, [self.lanforge_ip])

    # -- state-changing ----------------------------------------------------

    def configure_wifi(self, devices, ssid=None, password=None,
                       security=None, upstream=None) -> ActionResult:
        """Apply a Wi-Fi configuration. Tracker rows 13 to 19.

        Mirrors the Configure Wi-Fi dialog exactly, including which fields it
        leaves out. Two things here are easy to get wrong and both produce an
        opaque HTTP 500 rather than a useful error:

          * server_ip is the MANAGER ip (the dialog's #mgr_ip box), not the
            upstream port. Passing a port id here is silently wrong.
          * the key_management / 802.11w / certificate block must ALWAYS be
            present, even for a personal PSK -- the view reads
            data['key_management'] unconditionally (views.py:7730) and raises
            KeyError without it. The dialog only sends it for enterprise, so
            this is wider than the UI's own behaviour, on purpose.
          * enable_802_1x must NOT be sent as a boolean. Its checkbox is
            commented out in the dialog, so the real request omits the field;
            posting `false` there gets "TypeError: 'bool' object is not
            iterable" (views.py:8055). Verified against the live manager:
            omitted -> 200, false -> 500, "False" -> 200. It is omitted here.
        """
        eap = dict(self.cfg.get("network.eap") or {})
        encryption = encryption_code(
            security or self.cfg.get("network.security", "wpa2-personal"))

        payload = {
            "server_ip": (self.cfg.get("network.server_ip")
                          or upstream_ip_of(upstream) or self.lanforge_ip),
            "ssid": ssid or self.cfg.require("network.ssid"),
            "password": password if password is not None
                        else self.cfg.get("network.password", ""),
            "encryption": encryption,
            "eap_method": eap.get("method", ""),
            "eap_identity": eap.get("identity", ""),
            "lanforge_ip": self.lanforge_ip,
        }

        extras = dict(self.cfg.get("network.extras") or {})

        def cert(name):
            # The dialog sends the literal string "NA" for an empty field.
            return eap.get(name) or "NA"

        payload.update({
            "key_management": extras.get("key_management", "NA"),
            "pairwise": extras.get("pairwise", "NA"),
            "ieee802_11w": extras.get("ieee80211w", "NA"),
            "private_key": cert("private_key"),
            "ca_cert": cert("ca_cert"),
            "client_cert": cert("client_cert"),
            "pk_passwd": cert("pk_password"),
            "pac_file": cert("pac_file"),
            "enable_802_11u": bool(extras.get("enable_80211u", False)),
            "enable_pkc": bool(extras.get("pkc", False)),
            "roam_ft_ds": bool(extras.get("roam_ft_ds", False)),
            "bss_transition": bool(extras.get("bss_transition", False)),
            "power_save": bool(extras.get("power_save", False)),
            "disable_ofdma": bool(extras.get("disable_ofdma", False)),
        })
        # enable_802_1x is deliberately NEVER added -- see the docstring.

        targets, skipped = [], []
        for dev in devices:
            serial, resource = device_ids(dev)
            if resource is None:
                skipped.append((dev.label, "no LANforge resource id"))
                continue
            payload[serial] = [resource, dev.label or f"device_{serial}"]
            targets.append(dev.label)

        result = self._send("configure_wifi", "/configure_wifi/", payload, targets)
        result.skipped = skipped
        return result

    def start_app(self, devices) -> ActionResult:
        """Start the Interop app on Android devices. Tracker row 23.

        Note the asymmetry with stop_app, which is easy to miss and silently
        wrong: /start_app/ takes JSON whose value is a LIST
        [resource, username, device-type], while /stop_app/ takes a form whose
        value is the bare resource string. Sending a scalar here does not
        error -- it just does not start anything.
        """
        payload = {"lanforge_ip": self.lanforge_ip}
        targeted, skipped = [], []
        for dev in devices:
            if dev.os != "android" or not dev.adb_key:
                continue
            serial, resource = device_ids(dev)
            if resource is None:
                skipped.append((dev.label, "no LANforge resource id"))
                continue
            payload[serial] = [resource,
                               dev.name or f"device_{serial}",
                               "Android"]
            targeted.append(dev.label)
        result = self._send("start_app", "/start_app/", payload, targeted)
        result.skipped = skipped
        return result

    def stop_app(self, devices) -> ActionResult:
        """Stop the Interop app on Android devices. Tracker row 20."""
        payload, targeted, skipped = self._android_map(devices)
        payload["lanforge_ip"] = self.lanforge_ip
        result = self._send("stop_app", "/stop_app/", payload, targeted, as_json=False)
        result.skipped = skipped
        return result

    def toggle_wifi(self, devices, state: str) -> ActionResult:
        """Enable or disable Wi-Fi. Tracker rows 25 and 26.

        state is passed through to the WebGUI unchanged ('enable'/'disable').
        """
        phone_data = {"wifi_state": state, "lanforge_ip": self.lanforge_ip}
        laptop_data = []
        has_phone = False

        for dev in devices:
            if dev.os == "android" and dev.adb_key:
                serial, resource = device_ids(dev)
                if resource is None:
                    continue
                phone_data[serial] = resource
                has_phone = True
            elif dev.os in ("windows", "linux", "mac"):
                shelf, _, resource = dev.resource_id.partition(".")
                laptop_data.append({
                    "id": dev.resource_id,
                    "shelf": shelf,
                    "resource": resource,
                    "port": (dev.port or "").split(".")[-1],
                    "wifi_state": state,
                    "lanforge_ip": self.lanforge_ip,
                })

        payload = {
            "phone_data": phone_data if has_phone else None,
            "laptop_data": laptop_data,
            "iphone_data": None,
        }
        return self._send(f"toggle_wifi[{state}]", "/toggle_wifi/", payload,
                          [d.label for d in devices])

    def forget_networks(self, devices) -> ActionResult:
        """Forget all saved networks on Android. Tracker row 27.

        Known issue WC-2086: 'Forget all n/w' and 'clear wifi' behave
        differently. Expect this to be an XFAIL until that is resolved.
        """
        payload, targeted, skipped = self._android_map(devices)
        payload["lanforge_ip"] = self.lanforge_ip
        result = self._send("forget_networks", "/clear_wifi_profiles/", payload,
                            targeted, as_json=False)
        result.skipped = skipped
        return result
