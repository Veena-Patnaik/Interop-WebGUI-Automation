# Command reference

Everything you can run, what it changes, and what it tells you.

Python 3.8+ and network access to the manager. The core needs no third-party
packages; `openpyxl` is needed only for the Excel tracker.

---

## The one rule

**A `run` is a DRY RUN unless you pass `--live`.** Without it nothing is sent
to the lab: the harness walks every row, builds every payload and writes a
full report, but makes no request that changes device state. Use it freely.

Rows that reboot devices, turn Wi-Fi off or wipe saved profiles need
`--allow-destructive` **as well as** `--live`.

---

## Read-only commands

Safe at any time. None of these change anything in the lab.

### `preflight` — is the lab fit to test?

```bash
python run_sanity.py preflight --lab vizag
```

Every device in scope, its OS, IP, SSID, signal and software version; what is
phantom; the detected upstream; and a verdict of **READY** or **BLOCKED**.
Run this first, always. If it says BLOCKED, a live run will not start.

### `inventory` — just the devices

```bash
python run_sanity.py inventory --lab vizag
python run_sanity.py inventory --lab vizag --os android
```

The device table without the gates. `--os` takes android, windows, linux,
mac or ios.

### `upstream` — which port faces the DUT

```bash
python run_sanity.py upstream --lab vizag
```

Auto-detection works by finding the manager port sharing a subnet with
associated stations. **With no client on the target SSID it cannot infer
anything** and says so. Pin it instead with `--upstream 1.1.eth3`, or set
`upstream.port` in the lab profile.

### `list` — what testcases exist

```bash
python run_sanity.py list --lab vizag
python run_sanity.py list --lab vizag --tracker "Release 5.5.4 Testing.xlsx"
```

All 20 rows with area, whether each is destructive or slow, and — with
`--tracker` — the last Status recorded in your spreadsheet.

### `columns` — what a REST endpoint supports

```bash
python run_sanity.py columns --lab vizag --endpoint /ports/1/list
```

Asks LANforge for a column that cannot exist and prints the list it objects
with. Useful after a LANforge upgrade to see what changed.

> **Git Bash mangles the endpoint.** `/ports/1/list` becomes
> `C:/Program Files/Git/ports/...`. Use PowerShell, double the slash
> (`//ports/1/list`), or set `MSYS_NO_PATHCONV=1`.

---

## Running testcases

### The shape of it

```bash
python run_sanity.py run --lab vizag [what to run] [--live] [--allow-destructive]
```

### Choosing what runs

| flag | picks |
|---|---|
| `--rows 19` | one row |
| `--rows 13-15,25` | ranges and lists, mixed |
| `--rows all` | everything implemented |
| `--area controls` | a whole area; repeatable, narrows `--rows` |
| `--from-tracker` | rows ticked in the spreadsheet's `Run` column |
| `--rerun FAIL` | rows whose last tracker Status matches |

The banner prints `selected :` naming which source was used. An unknown row
is an error, not a silent skip.

### Other flags

| flag | effect |
|---|---|
| `--live` | actually send. Without it, nothing is sent. |
| `--allow-destructive` | also run rows 25–28 (reboot, Wi-Fi off, forget networks) |
| `--quick` | skip the slow rows (reboot, and the performance lane) |
| `--build 5.5.4` | build label recorded in every report |
| `--tracker <file.xlsx>` | fill a **copy** of the release tracker |
| `--run-id <name>` | name the artifacts folder instead of a timestamp |
| `--no-evidence` | skip raw API capture (smaller, less defensible) |

### Worked examples

```bash
# See what would happen. Sends nothing.
python run_sanity.py run --lab vizag --rows 13-32

# The safe rows, for real.
python run_sanity.py run --lab vizag --rows 13-24 --live --build 5.5.4

# One row you are debugging.
python run_sanity.py run --lab vizag --rows 21 --live

# A whole area.
python run_sanity.py run --lab vizag --area controls --live --allow-destructive

# Everything, and fill the tracker.
python run_sanity.py run --lab vizag --rows 13-32 --live --allow-destructive \
       --build 5.5.4 --tracker "Release 5.5.4 Testing.xlsx"

# Only what failed last build.
python run_sanity.py run --lab vizag --rerun FAIL,BLOCKED --live --build 5.5.5
```

### Pointing at a different lab

Any setting can be overridden without touching a file:

```bash
python run_sanity.py preflight --manager 192.168.10.6 --ssid NETGEAR_wpa2
python run_sanity.py run --lab vizag --ssid OtherAP --security wpa3-personal \
       --upstream 1.1.eth2 --rows 13 --live
```

Precedence: **CLI flag > `ISANITY_*` env var > lab profile > built-in default.**

---

## Exit codes

Meant for CI — the shell tells you what happened without reading the report.

| code | meaning |
|---|---|
| `0` | everything passed |
| `1` | a product failure — raise it |
| `2` | blocked by the environment — not a product defect |
| `3` | the harness itself broke, or your selection was invalid |

---

## After a run

Every run writes a self-describing folder to `artifacts/<run-id>/`:

```
results.json       full record -- every checkpoint, timing and payload
results.csv        one row per testcase        <- open in Excel
checkpoints.csv    one row per checkpoint      <- the pass/fail proof points
junit.xml          CI (BLOCKED maps to skipped)
report.html        for whoever was not in the lab
<tracker>__<run-id>.xlsx    a COPY of the release tracker, filled in
00_preflight__*.json        raw API snapshot before anything was sent
tc<row>_before/after.json   per-row raw capture
99_final__*.json            raw API snapshot after the run
```

Both CSVs carry the build label, the manager's own **sw version and build
date**, the rig, the mode and the run id on *every row*, so a release's worth
of folders concatenate into one sheet:

```bash
# all runs this release, one sheet
head -1 artifacts/run-*/results.csv | head -2 > all.csv
tail -q -n +2 artifacts/run-*/results.csv >> all.csv
```

Name the folder yourself with `--run-id 5.5.4-full` instead of a timestamp.


### `tools/consolidate.py` — merge runs into one report

```bash
python tools/consolidate.py --out artifacts/consolidated
python tools/consolidate.py --out artifacts/x artifacts/live-full artifacts/live-toggle
```

A full pass is rarely one run — destructive rows go separately, and re-runs
land in their own folders. This takes the **newest run containing each row**,
so a re-run supersedes the original rather than appearing twice.

### `tools/checkpoints_doc.py` — regenerate CHECKPOINTS.md

```bash
python tools/checkpoints_doc.py                     # newest run
python tools/checkpoints_doc.py artifacts/<run>/results.json
```

Generated from a real run, so the doc cannot drift from the code.

### `tools/yaml_to_json.py` — for hosts without PyYAML

```bash
python tools/yaml_to_json.py
```

Writes a `.json` beside every config `.yaml`. The loader prefers YAML and
falls back to JSON. **Takes no arguments and runs immediately.**

---

## Tests

```bash
python -m unittest discover -s tests -q
```

99 offline tests. No lab needed — run them before trusting a change.

---

## Typical build day

```bash
python run_sanity.py preflight --lab vizag                      # 1. lab fit?
python run_sanity.py run --lab vizag --rows 13-32               # 2. dry run
python run_sanity.py run --lab vizag --rows 13-32 --live \
       --allow-destructive --build 5.5.4 \
       --tracker "Release 5.5.4 Testing.xlsx"                   # 3. for real
python tools/consolidate.py --out artifacts/consolidated        # 4. one report
```

Close the tracker in Excel before step 3, or the copy cannot be written.
