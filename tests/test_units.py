"""Offline unit tests. No lab, no network, no third-party packages.

    python -m unittest discover -s tests -v

Every case here encodes a defect found while building against the real lab.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from isanity import config as config_mod
from isanity import upstream as upstream_mod
from isanity.errors import ConfigError
from isanity.model import (Device, normalise_os, normalise_signal,
                           short_version, valid_ipv4)


class TestOsNormalisation(unittest.TestCase):
    def test_plain_names(self):
        self.assertEqual(normalise_os("Android"), "android")
        self.assertEqual(normalise_os("Windows"), "windows")
        self.assertEqual(normalise_os("Mac OS"), "mac")

    def test_interop_suffix_is_stripped(self):
        """Regression: 'Linux/Interop' once dropped every Linux client."""
        self.assertEqual(normalise_os("Linux/Interop"), "linux")
        self.assertEqual(normalise_os("Windows/Interop"), "windows")

    def test_unknown_and_empty(self):
        self.assertEqual(normalise_os(None), "unknown")
        self.assertEqual(normalise_os(""), "unknown")


class TestSignalNormalisation(unittest.TestCase):
    def test_mixed_formats(self):
        """Regression: the ports endpoint returns both '-19' and '-15 dBm'."""
        self.assertEqual(normalise_signal("-19"), -19)
        self.assertEqual(normalise_signal("-15 dBm"), -15)

    def test_sentinels_are_not_readings(self):
        self.assertIsNone(normalise_signal(0))
        self.assertIsNone(normalise_signal("-127"))
        self.assertIsNone(normalise_signal(""))
        self.assertIsNone(normalise_signal(None))


class TestIpValidation(unittest.TestCase):
    def test_rejects_unassigned_and_link_local(self):
        self.assertFalse(valid_ipv4("0.0.0.0"))
        self.assertFalse(valid_ipv4("169.254.3.4"))
        self.assertFalse(valid_ipv4(""))
        self.assertFalse(valid_ipv4(None))

    def test_accepts_a_real_lease(self):
        self.assertTrue(valid_ipv4("192.168.50.147"))


class TestVersion(unittest.TestCase):
    def test_strips_arch_suffix(self):
        self.assertEqual(short_version("5.5.4  64bit"), "5.5.4")
        self.assertEqual(short_version(None), "")


class TestPassCriterion(unittest.TestCase):
    def _device(self, **kw):
        base = dict(resource_id="1.30", name="dev", os="android",
                    ip="192.168.50.147", ssid="ASUS_70_GT6")
        base.update(kw)
        return Device(**base)

    def test_passes_when_associated_with_a_lease(self):
        self.assertTrue(self._device().passes("ASUS_70_GT6"))

    def test_fails_on_wrong_ssid(self):
        d = self._device(ssid="OTHER")
        self.assertFalse(d.passes("ASUS_70_GT6"))
        self.assertIn("wrong SSID", d.why_not("ASUS_70_GT6"))

    def test_fails_without_a_lease(self):
        d = self._device(ip="0.0.0.0")
        self.assertFalse(d.passes("ASUS_70_GT6"))
        self.assertIn("no valid IPv4", d.why_not("ASUS_70_GT6"))

    def test_phantom_reported_distinctly(self):
        d = self._device(phantom=True)
        self.assertIn("phantom", d.why_not("ASUS_70_GT6"))

    def test_station_down_reported_distinctly(self):
        d = self._device(ip="0.0.0.0", ssid=None, station_down=True)
        self.assertIn("station down", d.why_not("ASUS_70_GT6"))

    def test_device_side_ssid_counts(self):
        """Android reports its own SSID via /adb even when /ports lags."""
        d = self._device(ssid=None, adb_ssid="ASUS_70_GT6")
        self.assertTrue(d.passes("ASUS_70_GT6"))


class FakeLanForge:
    def __init__(self, rows):
        self._rows = rows

    def ports(self, shelf=1, fields=None):
        return self._rows


class TestUpstreamDetection(unittest.TestCase):
    """The management-network trap, reproduced exactly as it happened."""

    MANAGER_IP = "192.168.245.117"

    ROWS = [
        # Manager uplinks
        ("1.1.eth0", {"alias": "eth0", "ip": "192.168.245.117", "mask": "255.255.248.0"}),
        ("1.1.eth1", {"alias": "eth1", "ip": "192.168.245.232", "mask": "255.255.248.0"}),
        ("1.1.eth3", {"alias": "eth3", "ip": "192.168.50.148", "mask": "255.255.255.0"}),
        # Clients: wired management NICs on the /21 ...
        ("1.29.en5",  {"alias": "en5",  "ip": "192.168.244.128", "ssid": ""}),
        ("1.93.enp0s31f6", {"alias": "enp0s31f6", "ip": "192.168.241.206", "ssid": ""}),
        ("1.110.enp1s0", {"alias": "enp1s0", "ip": "192.168.243.199", "ssid": ""}),
        ("1.96.eth0", {"alias": "eth0", "ip": "192.168.245.127", "ssid": ""}),
        # ... and Wi-Fi stations on the /24 test network
        ("1.29.en0",   {"alias": "en0",   "ip": "192.168.50.29",  "ssid": "ASUS_70_GT6"}),
        ("1.30.wlan0", {"alias": "wlan0", "ip": "192.168.50.147", "ssid": "ASUS_70_GT6"}),
        ("1.93.wlan0", {"alias": "wlan0", "ip": "192.168.50.31",  "ssid": "ASUS_70_GT6"}),
        ("1.110.wlan0", {"alias": "wlan0", "ip": "192.168.50.39", "ssid": "ASUS_70_GT6"}),
        ("1.154.en0",  {"alias": "en0",   "ip": "192.168.50.244", "ssid": "ASUS_70_GT6"}),
    ]

    def _cfg(self, **over):
        data = {"lab": {"manager_resource": "1.1"},
                "upstream": {"mode": "auto", "port": None,
                             "auto": {"exclude_management": True, "min_stations": 1}}}
        for k, v in over.items():
            config_mod._set_dotted(data, k, v)
        return config_mod.Config(data)

    def test_picks_the_test_network_not_management(self):
        choice = upstream_mod.detect(FakeLanForge(self.ROWS), self._cfg(), self.MANAGER_IP)
        self.assertEqual(choice.alias, "eth3")
        self.assertEqual(choice.matched, 5)
        self.assertTrue(choice.confident)

    def test_explicit_port_wins(self):
        cfg = self._cfg(**{"upstream.mode": "explicit", "upstream.port": "1.1.eth1"})
        choice = upstream_mod.detect(FakeLanForge(self.ROWS), cfg, self.MANAGER_IP)
        self.assertEqual(choice.alias, "eth1")
        self.assertTrue(choice.explicit)

    def test_unknown_explicit_port_is_an_error(self):
        cfg = self._cfg(**{"upstream.mode": "explicit", "upstream.port": "1.1.eth99"})
        with self.assertRaises(ConfigError):
            upstream_mod.detect(FakeLanForge(self.ROWS), cfg, self.MANAGER_IP)

    def test_refuses_to_guess_with_no_stations(self):
        rows = [r for r in self.ROWS if not str(r[1].get("ssid"))]
        with self.assertRaises(ConfigError):
            upstream_mod.detect(FakeLanForge(rows), self._cfg(), self.MANAGER_IP)


class TestConfig(unittest.TestCase):
    def test_cli_overrides_profile(self):
        cfg = config_mod.load(None, {"lab.manager": "10.0.0.1"})
        self.assertEqual(cfg.get("lab.manager"), "10.0.0.1")

    def test_defaults_are_present(self):
        cfg = config_mod.load(None)
        self.assertEqual(cfg.get("lab.rest_port"), 8080)
        self.assertEqual(cfg.get("criteria.connect_timeout_s"), 120)

    def test_missing_required_value_explains_itself(self):
        cfg = config_mod.load(None)
        with self.assertRaises(ConfigError) as ctx:
            cfg.require("lab.manager")
        self.assertIn("lab.manager", str(ctx.exception))

    def test_secret_resolution(self):
        cfg = config_mod.Config({"network": {"password": "!secret wifi_password"}},
                                {"wifi_password": "hunter2"})
        self.assertEqual(cfg.get("network.password"), "hunter2")

    def test_missing_secret_is_an_error(self):
        cfg = config_mod.Config({"network": {"password": "!secret nope"}}, {})
        with self.assertRaises(ConfigError):
            cfg.get("network.password")

    def test_secrets_are_redacted_when_printing(self):
        cfg = config_mod.Config({"network": {"password": "!secret wifi_password"}},
                                {"wifi_password": "hunter2"})
        self.assertNotIn("hunter2", str(cfg.as_dict()))


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestConfigIsolation(unittest.TestCase):
    """Regression: load() used to mutate the module-level DEFAULTS in place."""

    def test_overrides_do_not_leak_between_loads(self):
        first = config_mod.load(None, {"lab.manager": "10.0.0.1"})
        self.assertEqual(first.get("lab.manager"), "10.0.0.1")
        second = config_mod.load(None)
        self.assertIsNone(second.get("lab.manager"),
                          "override leaked into DEFAULTS between load() calls")

    def test_defaults_object_is_untouched(self):
        config_mod.load(None, {"criteria.connect_timeout_s": 999})
        self.assertEqual(config_mod.DEFAULTS["criteria"]["connect_timeout_s"], 120)


class TestActionTargeting(unittest.TestCase):
    """Regression: the middle segment of an /adb key is a constant 1, not the
    resource. Reading it from the key targeted resource 1 -- the LANforge
    manager -- on every device."""

    def setUp(self):
        from isanity import actions
        self.actions = actions

    def test_serial_comes_from_the_key_tail(self):
        self.assertEqual(
            self.actions.adb_serial("1.1.BYEQ6LSCDQOVO7GE"), "BYEQ6LSCDQOVO7GE")

    def test_resource_comes_from_resource_id_not_the_key(self):
        dev = Device(resource_id="1.30", name="vivo", os="android",
                     adb_key="1.1.BYEQ6LSCDQOVO7GE")
        serial, resource = self.actions.device_ids(dev)
        self.assertEqual(serial, "BYEQ6LSCDQOVO7GE")
        self.assertEqual(resource, "30",
                         "resource must come from resource-id, never the ADB key")

    def test_device_without_a_resource_is_untargetable(self):
        dev = Device(resource_id="1.1.R9ZY30RD0KW", name="GalaxyTabA9",
                     os="android", adb_key="1.1.R9ZY30RD0KW")
        _, resource = self.actions.device_ids(dev)
        self.assertIsNone(resource,
                          "a device with no numeric resource must not be targeted")

    def test_untargetable_devices_are_skipped_not_silently_dropped(self):
        good = Device(resource_id="1.30", name="vivo", os="android",
                      adb_key="1.1.SERIALGOOD")
        bad = Device(resource_id="1.1.NORES", name="GalaxyTabA9", os="android",
                     adb_key="1.1.NORES")
        payload, targeted, skipped = self.actions.Actions._android_map([good, bad])
        self.assertEqual(payload, {"SERIALGOOD": "30"})
        self.assertEqual(targeted, ["vivo"])
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0][0], "GalaxyTabA9")


class TestActionSafety(unittest.TestCase):
    """Actions must never fire unless dry_run was explicitly turned off."""

    class _Gui:
        def __init__(self):
            self.calls = []
            self.csrf_token = "token"

        def url(self, p):
            return "http://x" + p

        def post(self, *a, **k):
            self.calls.append(a)
            return 200, "", ""

        def _open(self, *a, **k):
            raise AssertionError("dry run must not open a connection")

    def _cfg(self):
        return config_mod.load(None, {"lab.manager": "10.0.0.1",
                                      "network.ssid": "X"})

    def test_dry_run_is_the_default(self):
        from isanity.actions import Actions
        gui = self._Gui()
        acts = Actions(gui, self._cfg())
        self.assertTrue(acts.dry_run)
        dev = Device(resource_id="1.30", name="d", os="android",
                     adb_key="1.1.S1")
        result = acts.stop_app([dev])
        self.assertTrue(result.dry_run)
        self.assertEqual(gui.calls, [], "dry run must not send anything")
        self.assertTrue(result.ok)


class TestConfigureWifiPayload(unittest.TestCase):
    """Pins the two payload rules that each cost a live HTTP 500 to find."""

    class _Cfg:
        def __init__(self, d):
            self.d = d

        def get(self, k, default=None):
            return self.d.get(k, default)

        def require(self, k):
            return self.d[k]

    def _payload(self, security="wpa2-personal"):
        from isanity.actions import Actions
        from isanity.model import Device
        cfg = self._Cfg({"lab.manager": "10.0.0.1", "network.ssid": "S",
                         "network.security": security, "network.password": "p"})
        acts = Actions(gui=None, cfg=cfg, dry_run=True)
        dev = Device(resource_id="1.30", name="phone", os="android",
                     adb_key="1.1.SERIAL")
        return acts.configure_wifi([dev]).payload

    def test_enable_802_1x_is_never_sent(self):
        # A bool here is an HTTP 500: "'bool' object is not iterable" at
        # views.py:8055. The dialog omits the field, so we do too.
        self.assertNotIn("enable_802_1x", self._payload())

    def test_key_management_is_always_sent_even_for_a_personal_psk(self):
        # The view reads it unconditionally (views.py:7730) and raises
        # KeyError without it, even though the dialog only sends it for
        # enterprise.
        self.assertIn("key_management", self._payload("wpa2-personal"))
        self.assertIn("key_management", self._payload("wpa3-enterprise"))

    def test_encryption_is_translated_to_the_wire_code(self):
        self.assertEqual(self._payload("wpa2-personal")["encryption"], "psk2")

    def test_server_ip_is_the_manager_not_an_upstream_port(self):
        self.assertEqual(self._payload()["server_ip"], "10.0.0.1")

    def test_every_remaining_boolean_really_is_a_bool(self):
        payload = self._payload()
        for key in ("enable_802_11u", "enable_pkc", "roam_ft_ds",
                    "bss_transition", "power_save", "disable_ofdma"):
            self.assertIsInstance(payload[key], bool, key)


class TestAvailableColumns(unittest.TestCase):
    """A 4xx body is the answer, not noise: LANforge replies to a bad 'fields'
    query with the real column list."""

    BODY = ('{"status":"BAD_REQUEST","error_list":['
            '"Columns do not include [__x__]. Column name case matters.",'
            '"existing columns: port, phantom, down, ip, sec, alias"]}')

    def _lf(self, raiser):
        from isanity.lanforge import LanForge
        lf = LanForge.__new__(LanForge)

        class C:
            get_json = staticmethod(raiser)
        lf.client = C()
        return lf

    def test_parses_columns_out_of_the_error_body(self):
        from isanity.errors import ApiError

        def boom(path, params):
            e = ApiError("HTTP 400 from x")
            e.body = self.BODY
            raise e

        cols = self._lf(boom).available_columns("/ports/1/list")
        self.assertEqual(cols, ["port", "phantom", "down", "ip", "sec", "alias"])

    def test_plain_text_body_also_works(self):
        from isanity.errors import ApiError

        def boom(path, params):
            e = ApiError("HTTP 400")
            e.body = "existing columns: a, b, c"
            raise e

        self.assertEqual(self._lf(boom).available_columns("/x"), ["a", "b", "c"])

    def test_unparseable_body_returns_empty_not_a_crash(self):
        from isanity.errors import ApiError

        def boom(path, params):
            e = ApiError("HTTP 500")
            e.body = "<html>nope</html>"
            raise e

        self.assertEqual(self._lf(boom).available_columns("/x"), [])

    def test_endpoint_that_accepts_the_bad_field(self):
        self.assertEqual(
            self._lf(lambda path, params: {"ok": 1}).available_columns("/x"), [])


# -- CSV reporting ---------------------------------------------------------

class CsvReports(unittest.TestCase):
    """The run folder is the evidence pack; CSV is how it reaches a sheet."""

    def _results(self):
        from isanity.verdict import BLOCKED, Check, PASS, TestResult
        r1 = TestResult(row=13, area="Configuration", title="Android config",
                        verdict=PASS, duration_s=1.5,
                        actions=["POST /configure_wifi/"], evidence=["tc13.json"],
                        notes=["one device untargetable"])
        r1.checks = [
            Check("CP1", "devices present", "at least one", "5 found", PASS),
            Check("CP2", "joined the SSID", "ASUS_70_GT6",
                  "line one\nline two", PASS),
        ]
        r2 = TestResult(row=14, area="Configuration", title="iOS switch",
                        verdict=BLOCKED, duration_s=0.0)
        r2.checks = [Check("CP0", "runnable here", "runnable",
                           "no iOS device", BLOCKED,
                           hint="Environment, not product.")]
        return [r2, r1]          # deliberately out of order

    def _meta(self):
        return {"run_id": "r1", "generated": "2026-12-28T10:00:00",
                "build": "5.5.4", "manager_build_date": "2026-12-27 00",
                "manager_sw_version": "5.5.4  64bit", "lab": "vizag",
                "manager": "192.168.245.117", "ssid": "ASUS_70_GT6",
                "mode": "live"}

    def _read(self, writer, name):
        import csv
        import io
        import tempfile
        from pathlib import Path
        from isanity import report as report_mod
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / name
            writer(p, self._results(), self._meta())
            with io.open(p, encoding="utf-8", newline="") as fh:
                return list(csv.DictReader(fh))

    def test_results_csv_one_row_per_testcase_in_row_order(self):
        from isanity import report as report_mod
        rows = self._read(report_mod.write_csv, "results.csv")
        self.assertEqual([r["row"] for r in rows], ["13", "14"])

    def test_every_csv_row_carries_the_build_under_test(self):
        """A CSV that loses its build cannot be merged across releases."""
        from isanity import report as report_mod
        for writer, name in ((report_mod.write_csv, "results.csv"),
                             (report_mod.write_checks_csv, "checkpoints.csv")):
            for r in self._read(writer, name):
                self.assertEqual(r["manager_build_date"], "2026-12-27 00")
                self.assertEqual(r["manager_sw_version"], "5.5.4  64bit")
                self.assertEqual(r["build"], "5.5.4")

    def test_results_csv_counts_failed_checkpoints(self):
        from isanity import report as report_mod
        rows = {r["row"]: r for r in self._read(report_mod.write_csv,
                                                "results.csv")}
        self.assertEqual(rows["13"]["checks_not_passed"], "0")
        self.assertEqual(rows["14"]["checks_not_passed"], "1")
        self.assertEqual(rows["13"]["evidence_files"], "1")

    def test_checkpoints_csv_is_one_row_per_checkpoint(self):
        from isanity import report as report_mod
        rows = self._read(report_mod.write_checks_csv, "checkpoints.csv")
        self.assertEqual(len(rows), 3)
        self.assertEqual([r["check_id"] for r in rows], ["CP1", "CP2", "CP0"])

    def test_newlines_in_a_checkpoint_do_not_split_a_csv_row(self):
        """A multi-line 'actual' silently became two records before this."""
        from isanity import report as report_mod
        rows = self._read(report_mod.write_checks_csv, "checkpoints.csv")
        cp2 = [r for r in rows if r["check_id"] == "CP2"][0]
        self.assertEqual(cp2["actual"], "line one | line two")
        self.assertEqual(len(rows), 3)

    def test_blocked_checkpoint_keeps_its_hint(self):
        from isanity import report as report_mod
        rows = self._read(report_mod.write_checks_csv, "checkpoints.csv")
        cp0 = [r for r in rows if r["check_id"] == "CP0"][0]
        self.assertEqual(cp0["check_verdict"], "BLOCKED")
        self.assertIn("Environment", cp0["hint"])
