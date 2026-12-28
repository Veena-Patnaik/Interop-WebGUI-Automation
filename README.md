# Interop Sanity Automation

Automates the repetitive rows of the per-release Interop sanity suite against a
LANforge manager and the Interop WebGUI, so each build is checked by running one
command instead of by hand.

**No AI at runtime.** Claude was used to write this; nothing here calls out to a
model, a cloud service, or the internet. It talks only to the LANforge manager
you point it at.

---

## Quick start

```bash
python run_sanity.py preflight --lab vizag
```

That reads the lab, changes nothing, and tells you whether the rig is fit to
test. If it prints `READY`, you are set up correctly.

```bash
# the suite itself -- tracker rows 13 to 32
python run_sanity.py run --lab vizag --rows 13-32                 # dry run
python run_sanity.py run --lab vizag --rows 13-32 --live          # really act
python run_sanity.py run --lab vizag --rows 13-32 --live \
       --allow-destructive --build 5.5.4 \
       --tracker "Release 5.5.4 Testing.xlsx"                     # full build run

python run_sanity.py inventory --lab vizag --os android
python run_sanity.py upstream  --lab vizag
python run_sanity.py columns   --lab vizag --endpoint /ports/1/list
python -m unittest discover -s tests          # offline logic tests, no lab needed
```

**A run is a dry run unless you pass `--live`.** A dry run prints the exact
payload each row would send and sends nothing. Rows that reboot devices, turn
Wi-Fi off or wipe saved profiles additionally need `--allow-destructive`.

---

## Running it anywhere

The core (config, REST client, inventory, upstream detection, preflight, unit
tests) needs **only Python 3.8+ and the standard library**. No `requests`, no
`pytest`, no network beyond the manager itself.

| Machine | What to do |
|---|---|
| Normal dev box | `sh tools/bootstrap.sh` or `powershell -File tools\bootstrap.ps1` |
| Lab box, no PyPI | `pip download -r requirements.txt -d wheelhouse` on a networked box, copy the tree over, then `sh tools/bootstrap.sh --offline` |
| Lab box, nothing installed at all | Copy the tree and run `python run_sanity.py ...` directly. Config falls back to the `.json` profiles automatically. |

### On an always-on lab box

A laptop is the wrong host for a full run. The harness is the process that
polls the scheduler, collects the result and writes the evidence -- close the
laptop and LANforge keeps running the test with nobody collecting it, and the
orphaned instance then blocks the next run. Put it on something that stays up:

```bash
git clone <repo-url>
cd Interop_webGUI-Automation
cp config/secrets.example.yaml config/secrets.yaml
nano config/secrets.yaml              # once, per machine -- never committed
python run_sanity.py preflight --lab vizag
```

Then start the run so it survives your session ending:

```bash
screen -S sanity                      # or tmux
python run_sanity.py run --lab vizag --rows 13-32 --live \
       --allow-destructive --build 5.5.4 --run-id 5.5.4-full
# detach with ctrl-a d, log out, come back later and: screen -r sanity
```

`nohup ... > run.log 2>&1 &` works too, but `screen` lets you reattach and
watch rather than only reading the log afterwards.

Updates are `git pull`. Credentials stay out of git, so each box is configured
once and never again.

The optional packages only add features: `PyYAML` for YAML profiles, `openpyxl`
to write results into the release tracker, `pytest` for the testcase layer.

### YAML and JSON profiles

`config/labs/*.yaml` are the source of truth. `config/labs/*.json` are generated
copies for machines without PyYAML:

```bash
python tools/yaml_to_json.py     # regenerate after editing any YAML
```

When PyYAML is installed the `.yaml` file wins; when it is not, the `.json` file
is used. **Regenerate after editing, or an offline box will run stale config.**

---

## Choosing what to run

See what there is, with the tracker's last recorded Status beside each row:

```bash
python run_sanity.py list --lab vizag
```

Five ways to pick. The run banner prints a `selected :` line naming which one
you actually used.

| | |
|---|---|
| `--rows 19` | one row |
| `--rows 13-15,25` | ranges and lists, mixed |
| `--rows all` | everything implemented |
| `--area controls` | a whole area; repeatable, and narrows `--rows` |
| `--from-tracker` | the rows you ticked in the spreadsheet |
| `--rerun FAIL` | whatever the tracker says failed last build |

### Driving it from the spreadsheet

Add a column headed **`Run`** to the tracker, next to Status, and put an `x`
against the rows you want. Then:

```bash
python run_sanity.py run --lab vizag --from-tracker --live \
       --tracker "Release 5.5.4 Testing.xlsx"
```

`x`, `y`, `yes`, `run`, `true`, `1` and a tick all count; blank means no.
The header is found by name, not position, so it does not matter which column
you put it in or that the sheet's data starts at column C.

To chase last build's failures without ticking anything:

```bash
python run_sanity.py run --lab vizag --rerun FAIL,BLOCKED --live
```

Reading the tracker is read-only. Results are still written to a **copy**,
never to your workbook. If it is open in Excel the run says so and carries on
with `--rows`.

### Unknown rows are an error, not a silent skip

`--rows 99` used to select nothing, run nothing and exit `0` — indistinguishable
from a clean pass. It now stops and lists the rows that exist. So does a
typo like `1..5`, and `15-13` tells you to write `13-15`.

## The testcases

Rows map 1:1 onto the `S.No` column of the release tracker, so a run can write
its verdicts straight back into the sheet.

| Rows | Area | What runs |
|---|---|---|
| 13, 15-18 | Configuration | Push WPA2 config per OS, then verify against LANforge that each device associated and got a real lease |
| 14 | Configuration | Switch iOS between two SSIDs and back (needs `network.alt_ssid`) |
| 19 | Configuration | All OSes in **one** request -- the mixed-payload path, not a repeat of the rows above |
| 20 | Controls | Screen mirroring. Partly automated by design -- see below |
| 21-24 | Controls | Stop / start the Interop app, Android and iOS |
| 25 | Controls | Reboot everything at once, via the LANforge CLI (`reboot_os`) -- the WebGUI has no reboot route |
| 26, 27 | Controls | Disable / enable Wi-Fi across every OS at once |
| 28 | Controls | Forget all networks on Android (known issue WC-2086) |
| 29-32 | Performance | Throughput, video, mixed traffic, YouTube -- submitted to the WebGUI scheduler |

### Verdicts

The distinction that matters most is **FAIL vs BLOCKED**.

| Verdict | Meaning |
|---|---|
| `PASS` | The product did what the row says it should |
| `FAIL` | It did not. Raise it. |
| `BLOCKED` | The *environment* stopped the test -- no device of that OS, a busy scheduler, lab unreachable. **Not a product defect.** |
| `MANUAL` | Every machine-checkable part is green; the final call needs a person |
| `XFAIL` | Failed, and it is a known open issue (carries the Jira id) |
| `XPASS` | A known issue did *not* reproduce -- go and check whether it is fixed |
| `SKIP` | Deliberately out of scope |
| `ERROR` | The harness broke. A bug in these scripts, not in the product. |

Exit codes follow the same split, so CI can tell them apart:
`0` clean, `1` product failure, `2` environment blocked, `3` harness error.

### Checkpoints

No row is a bare pass/fail. Each one records named checkpoints with what was
expected, what was actually seen, and what to do about it -- printed whether
the row is green or red, so nobody needs an AI to interpret a failure:

```
TC 13  [FAIL ]  Configuration can be applied to all Android devices ...
      sent: configure_wifi: HTTP 200 -> /configure_wifi/ for 2 device(s)
      [PASS ] CP1  Android devices present and in scope
              expected: at least one
              actual  : 2: 21DN4608, comsz01110017
      [FAIL ] CP4  every targeted device reached ASUS_70_GT6 with a valid IPv4
              expected: all within 120s
              actual  : 1/2 ... 21DN4608: never reached the target -- on the
                        right SSID but no valid IPv4 (got 0.0.0.0)
              -> Association is happening but too slowly; usually DHCP.
```

### Row 20 is deliberately only half automated

Whether a mirrored screen is actually *rendering* is a visual judgement a
script cannot make. The row checks the two things that are objective -- is the
mirroring service listening, and does it serve -- and then reports `MANUAL`
rather than claiming a pass. Those two checks alone would have caught the
18 Nov failure (`WS closed: socket hang up`) without anyone opening a browser.

---

## Reports

Every run writes to `artifacts/<run-id>/`:

| File | For |
|---|---|
| `results.json` | The full record -- every checkpoint, timing and payload |
| `results.csv` | One row per testcase. Opens in Excel, pivots by build |
| `checkpoints.csv` | One row per checkpoint -- the proof behind every verdict |
| `junit.xml` | CI. `BLOCKED` maps to *skipped*, so a dead lab never shows as a product failure |
| `report.html` | The person who was not in the lab |
| `<tracker>__<run-id>.xlsx` | A **copy** of the release tracker with Status / Comments / Jira filled in |
| `*__ports.json`, `*__adb.json`, ... | Raw API snapshots before and after, for diffing against the next build |

### What a run records about itself

`--build 5.5.4` is a label a human types, so it can be wrong, stale or simply
forgotten. Every run therefore also records what the manager says about
itself, read from `/resource` during preflight:

| Field | Example |
|---|---|
| `manager_sw_version` | `5.5.4  64bit` |
| `manager_build_date` | `2026-12-27 00` (LANforge reports to the hour) |
| `started` / `finished` / `duration_s` | wall-clock bounds of the run |
| `selected` | which flag chose the rows (`--rows 13-32`, `--from-tracker`, ...) |
| `mode`, `allow_destructive` | whether anything was actually sent |
| `devices` | OS counts in scope at preflight |
| `harness_host`, `python` | which machine produced the folder |

These land in `results.json`, in the HTML header, and in **every row of both
CSVs** -- redundant within one file, essential across many, because a
release's worth of run folders can be concatenated into one sheet and pivoted
by build without a join.

So a run folder answers "which build was this, on which rig, on which day,
and what exactly was checked" without reference to anything outside it.

The tracker copy is never written in place. You merge it deliberately rather
than discovering your spreadsheet was rewritten underneath you. (It also
cannot be copied at all while the file is open in Excel -- close it first.)

---

## Things that cost a live HTTP 500 to discover

Recorded here so nobody re-derives them. All verified against the manager.

**`/configure_wifi/`**
- `encryption` takes a wire code, not the label the dialog shows:
  `wpa2-personal` -> `psk2`. Sending the label gets
  `UnboundLocalError: 'enc'` at `views.py:7728`. `isanity/actions.py` keeps
  config human-readable and translates.
- The `key_management` / 802.11w / certificate block must **always** be sent,
  even for a personal PSK -- the view reads it unconditionally
  (`views.py:7730`) and raises `KeyError` without it. The dialog itself only
  sends it for enterprise, so the suite is deliberately wider than the UI.
- `enable_802_1x` must **not** be sent as a boolean. Its checkbox is commented
  out in the dialog, so the real request omits the field; posting `false`
  gets `TypeError: 'bool' object is not iterable` (`views.py:8055`).
  Verified: omitted -> 200, `false` -> 500, `"False"` -> 200.
- `server_ip` is the **manager** IP, not the upstream port.

**`/start_app/` vs `/stop_app/`** are not symmetric:
`/start_app/` takes JSON whose value is a list `[resource, username, type]`;
`/stop_app/` takes a form whose value is the bare resource string. Sending a
scalar to `/start_app/` does not error -- it just does nothing.

**Resource ids are not stable.** LANforge reissues an Android's resource id
when its Interop app restarts (observed: `21DN4608` moved `1.10` -> `1.32`
across one stop/start). Any row that restarts the app tracks the **ADB serial**
instead, or every device looks like it vanished.

**`phantom` is not app state.** For an Android it means LANforge cannot reach
the device over ADB, which stays false when only the app is stopped. The app's
own instance id (`app-id`) is the direct signal; rows 21-24 watch both.

**`/check_ip/` is not a licence gate, whatever it looks like.** It reports
`flag: "true"|"false"` with an expiry, and reads exactly like the thing that
decides whether a performance test may run. It is not. On 2026-12-28 the Vizag
manager returned `{"flag": "false", "expiryDate": null}` and queued and ran
scheduler tests anyway, confirmed by hand in the WebGUI.

Rows 29-32 gated on it until then, so every run reported four rows `BLOCKED`
for an environment fault that did not exist -- the most expensive kind of wrong,
because a false BLOCKED looks responsible and nobody re-checks it. The licence
state is now **recorded as provenance and never blocks**; the verdict comes
from the submit and the poll, where a real licence problem would actually
surface.

The lesson generalises: gate on what demonstrably stops a test, not on what
looks authoritative. Before adding a gate, confirm by hand that the product
refuses when the signal is red.

---

## Configuration

Precedence, highest first:

```
CLI flag  >  ISANITY_* env var  >  config/labs/<lab>.yaml  >  built-in default
```

Nothing is silently guessed. An unresolvable value raises an error naming the
key and where to set it.

```bash
python run_sanity.py preflight --lab main
python run_sanity.py preflight --manager 192.168.10.6 --ssid NETGEAR_wpa2
python run_sanity.py preflight --lab vizag --upstream 1.1.eth3
ISANITY_LAB__MANAGER=10.0.0.5 python run_sanity.py preflight
```

Add a lab by copying a file in `config/labs/`. Nothing in the code knows about
any particular rig.

### Secrets

Passwords live only in `config/secrets.yaml`, which is gitignored. Profiles
reference them by name:

```yaml
network:
  password: "!secret wifi_password"
```

Copy `config/secrets.example.yaml` to `config/secrets.yaml` and fill it in.
Secrets are redacted whenever config is printed.

---

## How it is put together

```
run_sanity.py          CLI entry point
isanity/
  config.py            profile loading, precedence, secret resolution
  httpclient.py        JSON over HTTP on the standard library
  lanforge.py          read-only REST wrapper (verification half)
  model.py             Device dataclass, normalisation, pass criterion
  inventory.py         merges /resource + /ports + /adb into one device list
  upstream.py          upstream port auto-detection
  preflight.py         the ENV gate: is the lab fit to test?
  errors.py            ENV faults vs product faults
  actions.py           the write half: everything that changes lab state
  webgui.py            authenticated Django session (login + CSRF)
  poller.py            timeline polling -- per-device first-success times
  verdict.py           Check / TestResult / the verdict vocabulary
  known_issues.py      FAIL -> XFAIL against config/known_issues.yaml
  evidence.py          per-run API snapshots into artifacts/
  perf.py              the scheduler lane for rows 29-32
  report.py            console, JSON, JUnit, HTML, tracker .xlsx
  testcases/
    base.py            TestCase, Context, the runner, shared checkpoints
    configuration.py   rows 13-19
    controls.py        rows 20-28
    performance.py     rows 29-32
tests/test_units.py    offline logic tests (stdlib unittest)
tests/test_testcases.py  verdict, poller, known-issue and report tests
tools/                 bootstrap scripts, YAML to JSON converter
config/labs/           one file per rig
```

Two ideas carry the design:

**Verification is separate from action.** Actions go out through the WebGUI
(`actions.py`); every check comes back in through LANforge REST
(`lanforge.py`). They are deliberately different paths. The WebGUI's own
polling loop is part of what is under test -- if it is wrong about a device
being connected, a suite that asks it the same question is wrong in exactly
the same way. A `200` from an action proves only that the request was
queued; the poller decides whether anything happened.

**ENV failures are not product failures.** A phantom device, an unreachable
manager or a missing upstream yields `BLOCKED`, never `FAIL`. Devices already
phantom when the run starts are recorded as pre-existing and not counted. This
is what keeps a red result meaningful.

---

## Upstream auto-detection

The upstream is the manager port on the same subnet the Wi-Fi clients lease
addresses from. Three rules, each one earned by a wrong answer during
development:

1. Exclude the manager's own management interface.
2. Score only against **associated Wi-Fi stations** — scoring against all client
   IPs picks the management network, because the laptops' wired NICs live there
   and outvote the stations.
3. Break ties toward the narrower subnet.

Override any time with `--upstream 1.1.eth3` or `upstream.port` in the profile.

---

## Status

**Working now:** all twenty testcases for tracker rows 13-32, run live against
the Vizag rig; config, REST client, inventory, upstream detection, preflight
gate, authenticated WebGUI session, the action layer, timeline polling,
known-issue handling, evidence capture, six report formats, and 99 offline
tests that need no lab.

**Not automated, on purpose:** rows 1-5 (physical clustering) and the final
visual judgement in row 20.

### Action endpoints

Read out of the WebGUI's own JavaScript at `/interop_ui_1/`, verified live,
and recorded in `isanity/actions.py` and `isanity/perf.py`:

| Tracker rows | Endpoint | Body |
|---|---|---|
| 13-19 Configuration | `POST /configure_wifi/` | JSON: settings + `{serial: [resource, name]}` |
| 21-22 Stop app | `POST /stop_app/` | **form**, value is the bare resource |
| 23-24 Start app | `POST /start_app/` | **JSON**, value is `[resource, name, type]` |
| 25 Reboot | `POST /cli-json/reboot_os` (LANforge, port 8080) | `{shelf, resource}` -- not a WebGUI route |
| 26-27 Wi-Fi on/off | `POST /toggle_wifi/` | JSON: `phone_data` / `laptop_data` / `iphone_data` |
| 28 Forget networks | `POST /clear_wifi_profiles/` | form |
| 29-32 Performance | `POST /test_scheduler/` | form: `test_values`, `test_type`, `mydatajson`, ... |
| 29-32 monitoring | `GET /is_test_running`, `/getrunning_instancenames/`, `/get_script_logs/<i>` | read-only |
| provenance | `GET /check_ip/?ip=<manager>` | licence state -- recorded, **not** a gate (see above) |
| - | `GET /get_upstream_ports/?lanforge_ip=` | read-only |

Scheduler `test_type` tokens: `wifi_capacity_test` (throughput), `videotraffic`,
`mixed_traffic_test`, `youtube_streaming_test`. Others the UI exposes and this
suite does not yet drive: `qos_test`, `multicast_test`, `ftp_test`, `http_test`,
`pingtest`, `rvr_test`, `realbrowser_test`, `bandsteering_test`,
`port_reset_test`, `connectivity_test`, `interop_ability_test`, `speedtest`.

Device reboot is not a WebGUI route; it is a LANforge CLI call (`reboot_os`).

**Every action defaults to `dry_run=True`.** Construct `Actions(gui, cfg,
dry_run=False)` to actually change lab state. A dry run returns the exact
payload that would be sent, and sends nothing.

See `Interop_Test_Cases.md` and `Interop_Test_Procedures.md` for the test
definitions, and `Release 5.5.4 Testing.xlsx` for the per-release tracker this
is being automated into.
