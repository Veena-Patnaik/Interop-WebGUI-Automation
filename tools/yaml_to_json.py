#!/usr/bin/env python3
"""Convert the YAML config files to JSON.

Run this on a machine that has PyYAML, then copy the whole tree to a lab box
that has nothing but Python. The suite reads .json exactly as it reads .yaml.

    python tools/yaml_to_json.py
"""
import json
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("PyYAML is required to run this converter (pip install pyyaml)")

ROOT = Path(__file__).resolve().parent.parent
targets = list((ROOT / "config").rglob("*.yaml")) + list((ROOT / "config").rglob("*.yml"))

if not targets:
    sys.exit("no YAML files found under config/")

for src in targets:
    dst = src.with_suffix(".json")
    data = yaml.safe_load(src.read_text(encoding="utf-8")) or {}
    dst.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"{src.relative_to(ROOT)} -> {dst.relative_to(ROOT)}")
