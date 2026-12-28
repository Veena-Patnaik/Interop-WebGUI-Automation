"""Work out which manager port is the upstream for the test network.

The upstream is the LANforge port sitting on the same subnet the Wi-Fi clients
get their DHCP leases from.

Three rules, each one earned by a wrong answer during development:

  1. Exclude the manager's own management interface -- the IP you connected to.
  2. Score only against ASSOCIATED WI-FI STATIONS. Scoring against every client
     IP picks the management network, because the laptops' wired NICs live
     there and outvote the Wi-Fi stations.
  3. Break ties toward the narrowest subnet; a /21 management range will
     otherwise swallow a /24 test range.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field

from .errors import ConfigError
from .model import valid_ipv4

_UPLINK_PREFIXES = ("eth", "enp", "eno", "bond", "br")


@dataclass
class UpstreamChoice:
    port: str                      # "1.1.eth3"
    alias: str                     # "eth3"
    ip: str
    network: str                   # "192.168.50.0/24"
    matched: int                   # stations on this subnet
    total_stations: int
    candidates: list = field(default_factory=list)
    explicit: bool = False

    @property
    def confident(self) -> bool:
        return self.explicit or (self.matched > 0 and self.matched == self.total_stations)

    def describe(self) -> str:
        if self.explicit:
            return f"{self.alias} ({self.ip}) [set explicitly in config]"
        return (f"{self.alias} ({self.ip} on {self.network}) "
                f"[{self.matched} of {self.total_stations} stations]")


def detect(lf, cfg, manager_ip: str) -> UpstreamChoice:
    """Resolve the upstream port, honouring an explicit config value first."""
    mode = str(cfg.get("upstream.mode", "auto")).lower()
    explicit = cfg.get("upstream.port")

    ports = lf.ports()

    if mode == "explicit" or explicit:
        if not explicit:
            raise ConfigError("upstream.mode is 'explicit' but upstream.port is not set")
        for eid, rec in ports:
            if eid == explicit or rec.get("alias") == explicit:
                return UpstreamChoice(
                    port=eid, alias=rec.get("alias", explicit),
                    ip=str(rec.get("ip") or ""), network="", matched=0,
                    total_stations=0, explicit=True,
                )
        raise ConfigError(
            f"upstream.port {explicit!r} does not exist on this manager. "
            f"Run 'preflight' to list the available ports."
        )

    manager_resource = str(cfg.get("lab.manager_resource", "1.1"))

    # Rule 1: candidate uplinks on the manager, minus the management interface.
    candidates = []
    for eid, rec in ports:
        if not eid.startswith(manager_resource + "."):
            continue
        alias = str(rec.get("alias") or "")
        if not alias.lower().startswith(_UPLINK_PREFIXES):
            continue
        ip = str(rec.get("ip") or "").strip()
        if not valid_ipv4(ip):
            continue
        if cfg.get("upstream.auto.exclude_management", True) and ip == manager_ip:
            continue
        candidates.append((eid, alias, ip, str(rec.get("mask") or "255.255.255.0")))

    # Rule 2: score only against associated Wi-Fi stations.
    stations = []
    for eid, rec in ports:
        if eid.startswith(manager_resource + "."):
            continue
        ssid = str(rec.get("ssid") or "").strip()
        if not ssid or ssid.lower() in ("none", "<unknown ssid>"):
            continue
        if rec.get("phantom") or not valid_ipv4(rec.get("ip")):
            continue
        stations.append(str(rec.get("ip")).strip())

    if not candidates:
        raise ConfigError(
            "No upstream candidate found on the manager. Set upstream.port "
            "explicitly in the lab profile."
        )

    scored = []
    for eid, alias, ip, mask in candidates:
        try:
            net = ipaddress.IPv4Network(f"{ip}/{mask}", strict=False)
        except ValueError:
            continue
        hits = sum(1 for s in stations if ipaddress.IPv4Address(s) in net)
        scored.append((hits, net.prefixlen, eid, alias, ip, str(net)))

    # Rule 3: most stations wins, narrower subnet breaks the tie.
    scored.sort(key=lambda t: (-t[0], -t[1]))
    hits, _, eid, alias, ip, net = scored[0]

    min_stations = int(cfg.get("upstream.auto.min_stations", 1))
    if hits < min_stations:
        raise ConfigError(
            f"Upstream auto-detection found no subnet shared with any associated "
            f"station (best was {alias} on {net}). With no Wi-Fi clients connected "
            f"there is nothing to infer from -- set upstream.port explicitly, or "
            f"connect at least one device first."
        )

    return UpstreamChoice(
        port=eid, alias=alias, ip=ip, network=net, matched=hits,
        total_stations=len(stations),
        candidates=[(a, i, n, h) for h, _, _, a, i, n in scored],
    )
