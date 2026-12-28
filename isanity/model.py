"""Normalised device model.

The LANforge API exposes the same device through two different endpoints with
different field names and formats. Everything upstream of this module works
with the Device dataclass, never with raw JSON.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field

# LANforge spells the same OS a few different ways across endpoints.
_OS_ALIASES = {
    "android": "android",
    "ios": "ios",
    "apple ios": "ios",
    "linux": "linux",
    "windows": "windows",
    "win": "windows",
    "mac os": "mac",
    "macos": "mac",
    "mac": "mac",
    "osx": "mac",
}

_INVALID_IP_PREFIXES = ("0.0.0.0", "169.254.")


def normalise_os(raw: str | None) -> str:
    """Map any of the API's OS spellings onto a single lowercase token.

    LANforge tags an interop-enrolled client with a suffix, e.g.
    'Linux/Interop' for a Linux laptop running the agent versus plain 'Linux'
    for the manager itself. The suffix is dropped here; the distinction is
    preserved separately by Device.is_interop_client.
    """
    if not raw:
        return "unknown"
    text = str(raw).strip().lower()
    if text in _OS_ALIASES:
        return _OS_ALIASES[text]
    head = text.split("/")[0].strip()
    if head in _OS_ALIASES:
        return _OS_ALIASES[head]
    # Last resort: find any known OS token anywhere in the string.
    for token, canonical in _OS_ALIASES.items():
        if token in text:
            return canonical
    return head or "unknown"


def short_version(raw) -> str:
    """'5.5.4  64bit' -> '5.5.4'. Keeps version columns comparable."""
    if not raw:
        return ""
    return str(raw).strip().split()[0]


def normalise_signal(raw) -> int | None:
    """Parse RSSI.

    The ports endpoint is inconsistent: some rows give '-19', others '-15 dBm'.
    Returns dBm as an int, or None when there is no usable reading.
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    match = re.search(r"-?\d+", text)
    if not match:
        return None
    value = int(match.group())
    # 0 and -127 are the API's "no reading" sentinels, not real measurements.
    if value in (0, -127):
        return None
    return value


def valid_ipv4(ip, invalid_prefixes=_INVALID_IP_PREFIXES) -> bool:
    """True when the address is a real, routable-looking DHCP lease."""
    if not ip:
        return False
    text = str(ip).strip()
    for prefix in invalid_prefixes:
        if text.startswith(prefix):
            return False
    try:
        addr = ipaddress.IPv4Address(text)
    except ValueError:
        return False
    return not (addr.is_unspecified or addr.is_link_local or addr.is_loopback)


@dataclass
class Device:
    """One device under test, merged from /resource, /ports and /adb."""

    resource_id: str                  # "1.30" -- the join key across endpoints
    name: str = ""
    os: str = "unknown"

    # Connectivity (from /ports, or /adb for phone-side reporting)
    port: str | None = None           # "1.30.wlan0"
    ip: str | None = None
    ssid: str | None = None
    signal: int | None = None         # dBm, normalised
    channel: str | None = None
    freq: str | None = None
    dhcp_ms: int | None = None
    assoc_us: int | None = None       # "4way time (us)"

    # State
    phantom: bool = False             # device not present / not checked in
    down: bool = False

    # Build info (drives the upgrade test rows)
    sw_version: str | None = None
    build_date: str | None = None
    hostname: str | None = None

    # Android/iOS extras from /adb
    model: str | None = None
    release: str | None = None        # OS version
    app_id: str | None = None
    adb_ssid: str | None = None       # device's own view of its SSID
    adb_key: str | None = None        # full /adb key, needed for actions

    is_interop_client: bool = False   # device type carried an "/Interop" suffix
    station_down: bool = False        # machine is up but its Wi-Fi interface is not

    sources: list = field(default_factory=list)

    # -- derived -----------------------------------------------------------

    @property
    def online(self) -> bool:
        return not self.phantom

    @property
    def label(self) -> str:
        return self.name or self.hostname or self.resource_id

    @property
    def display_id(self) -> str:
        """Short id for tables.

        Devices enrolled in the Interop app but with no live LANforge resource
        are keyed by their long ADB serial; abbreviate it so columns line up.
        """
        rid = self.resource_id
        if len(rid) <= 10:
            return rid
        return rid[:4] + ".." + rid[-6:]

    def has_valid_ip(self, invalid_prefixes=_INVALID_IP_PREFIXES) -> bool:
        return valid_ipv4(self.ip, invalid_prefixes)

    def on_ssid(self, ssid: str) -> bool:
        """True when either LANforge or the device itself reports this SSID."""
        if not ssid:
            return False
        want = ssid.strip().lower()
        for candidate in (self.ssid, self.adb_ssid):
            if candidate and str(candidate).strip().lower() == want:
                return True
        return False

    def passes(self, ssid: str, invalid_prefixes=_INVALID_IP_PREFIXES) -> bool:
        """The suite-wide pass criterion.

        Connected to the expected SSID, holding a valid IPv4 address, present.
        """
        return self.online and self.on_ssid(ssid) and self.has_valid_ip(invalid_prefixes)

    def why_not(self, ssid: str, invalid_prefixes=_INVALID_IP_PREFIXES) -> str:
        """Human-readable reason the device fails the criterion.

        Printed on failure so nobody needs an AI to interpret a red run.
        """
        if self.phantom:
            return "phantom (not checked in to the manager)"
        if self.station_down:
            return "station down (host is up, Wi-Fi interface is not)"
        if not self.on_ssid(ssid):
            seen = self.ssid or self.adb_ssid or "<none>"
            return f"wrong SSID: on {seen!r}, expected {ssid!r}"
        if not self.has_valid_ip(invalid_prefixes):
            return f"no valid IPv4 (got {self.ip or '<none>'})"
        return "ok"
