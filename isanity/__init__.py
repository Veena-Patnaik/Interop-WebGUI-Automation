"""Interop WebGUI / LANforge sanity automation.

Design notes for maintainers
----------------------------
* Core runs on the Python standard library only. No 'requests' needed, so the
  suite works on a locked-down lab box with nothing installed but Python 3.
* PyYAML is optional. Config may be YAML or JSON; JSON needs no dependency.
* Verification is read-only REST against the LANforge manager (default :8080).
* Actions (configure wifi, reboot, start/stop app) live behind an interface so
  the REST and UI implementations are interchangeable.
"""

__version__ = "0.1.0"
