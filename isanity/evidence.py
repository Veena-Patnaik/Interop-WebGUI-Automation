"""Evidence capture.

Every run drops a folder under artifacts/ holding the raw API responses taken
before and after each action. When a row fails three builds from now, this is
what tells you whether the product changed or the lab did -- without needing
the lab, or this tooling, or an AI.
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path


class Evidence:
    """A per-run artifacts folder. Writing is best-effort and never fatal."""

    def __init__(self, root, run_id=None, enabled=True):
        self.enabled = bool(enabled)
        self.run_id = run_id or datetime.datetime.now().strftime("run-%Y%m%d-%H%M%S")
        self.dir = Path(root) / self.run_id
        self.files = []
        if self.enabled:
            self.dir.mkdir(parents=True, exist_ok=True)

    def _write(self, name, text):
        if not self.enabled:
            return None
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in name)
        path = self.dir / safe
        try:
            path.write_text(text, encoding="utf-8")
        except OSError as exc:
            return f"<could not write {safe}: {exc}>"
        rel = os.path.join(self.run_id, safe)
        self.files.append(rel)
        return rel

    def json(self, name, obj):
        try:
            text = json.dumps(obj, indent=2, default=str)
        except (TypeError, ValueError) as exc:
            text = f"<not serialisable: {exc}>\n{obj!r}"
        return self._write(name if name.endswith(".json") else name + ".json", text)

    def text(self, name, body):
        return self._write(name, body)

    def snapshot(self, lf, tag):
        """Raw /ports, /resource and /adb exactly as the manager returned them."""
        written = []
        for label, fn in (("ports", lf.ports), ("resources", lf.resources),
                          ("adb", lf.adb)):
            try:
                payload = fn()
            except Exception as exc:
                payload = {"error": f"{type(exc).__name__}: {exc}"}
            got = self.json(f"{tag}__{label}", payload)
            if got:
                written.append(got)
        return written

    def devices(self, name, devices):
        """The normalised view, so you can diff model changes, not just raw JSON."""
        rows = [{
            "resource_id": d.resource_id, "label": d.label, "os": d.os,
            "port": d.port, "ip": d.ip, "ssid": d.ssid, "adb_ssid": d.adb_ssid,
            "signal": d.signal, "phantom": d.phantom, "station_down": d.station_down,
            "sw_version": d.sw_version, "build_date": d.build_date,
        } for d in devices]
        return self.json(name, rows)
