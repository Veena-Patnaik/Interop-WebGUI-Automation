"""Configuration loading.

Order of precedence, highest first:

    CLI flag  >  environment variable  >  lab profile  >  built-in default

Nothing is silently guessed. A value that cannot be resolved raises ConfigError
with a message saying which key is missing and where to set it.

Format: YAML when PyYAML is installed, otherwise JSON. The same keys work in
both, so a lab box with no third-party packages can still run the suite.

Secrets: any string of the form "!secret <name>" is looked up in
config/secrets.yaml (or .json). That file is gitignored and is the only place
passwords live.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from .errors import ConfigError

try:
    import yaml  # optional
except ImportError:
    yaml = None

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
LABS_DIR = CONFIG_DIR / "labs"

SECRET_PREFIX = "!secret "

# Built-in defaults. A lab profile only needs to state what differs.
DEFAULTS = {
    "lab": {
        "name": "unnamed",
        "manager": None,
        "manager_resource": "1.1",
        "rest_port": 8080,
        "webgui_port": 5454,
        "timeout_s": 15,
        "webgui_user": "!secret webgui_user",
        "webgui_password": "!secret webgui_password",
    },
    "upstream": {
        "mode": "auto",
        "port": None,
        "auto": {"exclude_management": True, "min_stations": 1},
    },
    "network": {
        "ssid": None,
        "security": "wpa2-personal",
        "password": None,
        "alt_ssid": None,       # second SSID, for the switching row (14)
        "alt_password": None,
        "eap": {},
        "extras": {},
    },
    "devices": {
        "include_os": ["android", "windows", "linux", "mac"],
        "exclude_resource_ids": [],
        "exclude_names": [],
    },
    "criteria": {
        "connect_timeout_s": 120,
        "reboot_timeout_s": 300,
        "reboot_settle_s": 20,        # let devices actually go down first
        "app_start_timeout_s": 90,
        "app_stop_timeout_s": 90,
        "wifi_toggle_timeout_s": 90,
        "forget_timeout_s": 60,
        "settle_s": 10,               # keep watching after everyone is good
        "poll_interval_s": 5,
        "invalid_ip_prefixes": ["0.0.0.0", "169.254."],
    },
    "mirroring": {
        "port": 8000,                 # ws-scrcpy on the manager
    },
    "performance": {
        "enabled": True,
        "duration_min": 1,            # per test; row 31 forces 5
        "mixed_duration_min": 5,
        "overhead_s": 300,            # grace on top of the test's own duration
        "poll_interval_s": 10,
        "video": {"url": None, "source": "1", "quality": "2",
                  "timeout_s": 60, "request_rate": 1},
        "youtube": {"url": None, "resolution": "auto", "mode": "once"},
        "mixed": {"traffic_type": "lf_tcp", "direction": "mt_download",
                  "rate_mbps": 10, "qos_tos": "BK,BE,VI,VO",
                  "ftp_size_mb": 10, "http_size_mb": 10,
                  "mc_rate_mbps": 1, "ping_interval_s": 1, "ping_target": None},
    },
    "run": {"build": None, "artifacts_dir": "artifacts", "tracker_xlsx": None},
}

# Environment overrides: ISANITY_<KEY with dots as underscores>
ENV_PREFIX = "ISANITY_"


def _read_structured(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in (".yaml", ".yml"):
        if yaml is None:
            raise ConfigError(
                f"{path.name} is YAML but PyYAML is not installed. Either "
                f"'pip install pyyaml' or convert the file to JSON."
            )
        return yaml.safe_load(text) or {}
    return json.loads(text or "{}")


def _find(stem: Path) -> Path | None:
    """Accept .yaml, .yml or .json for the same logical file.

    When PyYAML is not installed, prefer .json so a box with no third-party
    packages still finds a usable profile.
    """
    order = (".yaml", ".yml", ".json") if yaml is not None else (".json", ".yaml", ".yml")
    for ext in order:
        candidate = stem.with_suffix(ext)
        if candidate.is_file():
            return candidate
    return None


def _deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for key, value in (over or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _coerce(text: str):
    low = text.strip().lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    try:
        return int(text)
    except ValueError:
        return text


class Config:
    """Dotted-key access over the merged configuration."""

    def __init__(self, data: dict, secrets: dict | None = None, source: str = "<memory>"):
        self._data = data
        self._secrets = secrets or {}
        self.source = source

    # -- access ------------------------------------------------------------

    def get(self, dotted: str, default=None):
        node = self._data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return self._resolve(node, dotted)

    def require(self, dotted: str):
        value = self.get(dotted)
        if value in (None, ""):
            raise ConfigError(
                f"Required setting {dotted!r} is not set.\n"
                f"  Set it in {self.source}, or pass the matching command-line "
                f"flag, or export {ENV_PREFIX}{dotted.replace('.', '_').upper()}."
            )
        return value

    def _resolve(self, value, dotted: str):
        if isinstance(value, str) and value.startswith(SECRET_PREFIX):
            name = value[len(SECRET_PREFIX):].strip()
            if name not in self._secrets:
                raise ConfigError(
                    f"{dotted} refers to secret {name!r}, which is not in "
                    f"config/secrets.yaml. Copy config/secrets.example.yaml to "
                    f"config/secrets.yaml and add it."
                )
            return self._secrets[name]
        return value

    def as_dict(self, redact=True) -> dict:
        """Full config for printing. Secrets are redacted by default."""
        def walk(node):
            if isinstance(node, dict):
                return {k: walk(v) for k, v in node.items()}
            if isinstance(node, list):
                return [walk(v) for v in node]
            if redact and isinstance(node, str) and node.startswith(SECRET_PREFIX):
                return "<secret: " + node[len(SECRET_PREFIX):].strip() + ">"
            return node
        return walk(self._data)


def load(lab: str | None = None, overrides: dict | None = None) -> Config:
    """Build the effective configuration for a run."""
    # Deep copy: _set_dotted mutates in place, and a shallow copy would write
    # CLI overrides straight back into the module-level DEFAULTS, leaking them
    # into every later load() in the same process.
    data = copy.deepcopy(DEFAULTS)
    source = "<defaults>"

    if lab:
        path = Path(lab)
        if not path.is_file():
            path = _find(LABS_DIR / lab) or Path(lab)
        if not path.is_file():
            available = sorted(p.stem for p in LABS_DIR.glob("*.*")) if LABS_DIR.is_dir() else []
            raise ConfigError(
                f"No lab profile {lab!r} in {LABS_DIR}. "
                f"Available: {', '.join(available) or '(none)'}"
            )
        data = _deep_merge(data, _read_structured(path))
        source = str(path)

    secrets = {}
    secrets_path = _find(CONFIG_DIR / "secrets")
    if secrets_path:
        secrets = _read_structured(secrets_path) or {}

    # Environment layer
    for env_key, env_val in os.environ.items():
        if not env_key.startswith(ENV_PREFIX):
            continue
        dotted = env_key[len(ENV_PREFIX):].lower().replace("__", ".")
        _set_dotted(data, dotted, _coerce(env_val))

    # CLI layer (highest)
    for dotted, value in (overrides or {}).items():
        if value is not None:
            _set_dotted(data, dotted, value)

    return Config(data, secrets, source)


def _set_dotted(data: dict, dotted: str, value) -> None:
    node = data
    parts = dotted.split(".")
    for part in parts[:-1]:
        node = node.setdefault(part, {})
        if not isinstance(node, dict):
            return
    node[parts[-1]] = value
