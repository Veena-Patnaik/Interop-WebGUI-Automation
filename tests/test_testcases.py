"""Offline tests for the verdict, poller, known-issue and reporting layers.

No lab, no network, no third-party packages. These pin the decisions that are
easy to get quietly wrong -- the FAIL/BLOCKED distinction above all, because a
suite that reports an unusable lab as a product defect is worse than no suite.
"""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from isanity import known_issues, perf, poller, report
from isanity.model import Device
from isanity.verdict import (BLOCKED, ERROR, FAIL, MANUAL, PASS, SKIP, XFAIL,
                             XPASS, Check, TestResult, check, roll_up)


def dev(rid, name="d", os="android", ip="192.168.50.5", ssid="TEST",
        phantom=False, port=None, adb_key=None):
    return Device(resource_id=rid, name=name, os=os, ip=ip, ssid=ssid,
                  phantom=phantom, port=port or f"{rid}.wlan0", adb_key=adb_key)


class TestVerdictRollup(unittest.TestCase):
    def test_worst_checkpoint_decides_the_row(self):
        self.assertEqual(roll_up([check("a", "", "", "", True),
                                  check("b", "", "", "", False)]), FAIL)

    def test_an_env_block_outranks_a_pass_but_not_a_fail(self):
        blocked = check("a", "", "", "", False, fail_verdict=BLOCKED)
        self.assertEqual(roll_up([check("p", "", "", "", True), blocked]), BLOCKED)
        self.assertEqual(roll_up([blocked, check("f", "", "", "", False)]), FAIL)

    def test_manual_beats_pass_so_a_human_row_never_shows_green(self):
        manual = check("m", "", "", "", False, fail_verdict=MANUAL)
        self.assertEqual(roll_up([check("p", "", "", "", True), manual]), MANUAL)

    def test_a_row_with_no_checkpoints_is_an_error_not_a_pass(self):
        self.assertEqual(roll_up([]), ERROR)

    def test_skip_never_drags_a_green_row_down(self):
        self.assertEqual(roll_up([check("p", "", "", "", True),
                                  Check("s", "", "", "", SKIP)]), PASS)


class TestExitCodes(unittest.TestCase):
    """CI must be able to tell a broken product from a broken lab."""

    def _r(self, verdict):
        return TestResult(row=1, area="x", title="t", verdict=verdict)

    def test_clean_run(self):
        self.assertEqual(report.exit_code([self._r(PASS), self._r(XFAIL)]), 0)

    def test_product_failure(self):
        self.assertEqual(report.exit_code([self._r(PASS), self._r(FAIL)]), 1)

    def test_environment_block_is_not_a_product_failure(self):
        self.assertEqual(report.exit_code([self._r(PASS), self._r(BLOCKED)]), 2)

    def test_a_real_failure_outranks_a_block(self):
        self.assertEqual(report.exit_code([self._r(BLOCKED), self._r(FAIL)]), 1)

    def test_harness_error_is_loudest(self):
        self.assertEqual(
            report.exit_code([self._r(FAIL), self._r(ERROR)]), 3)


class FakeLanForge:
    """Replays a scripted sequence of inventories, one per poll."""

    def __init__(self, frames):
        self.frames = list(frames)
        self.calls = 0

    def _next(self):
        frame = self.frames[min(self.calls, len(self.frames) - 1)]
        self.calls += 1
        return frame


class FakeConfig:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def require(self, key):
        return self.values[key]


class TestPoller(unittest.TestCase):
    """The poller is patched at inventory.build, the single seam it uses."""

    def _run(self, frames, predicate, timeout=10, **kw):
        from isanity.testcases import base  # noqa: F401
        from isanity import poller as mod

        class Inv:
            def __init__(self, devices):
                self.devices = devices
                self.excluded = []
                self.pre_existing_phantom = []

        seq = iter(frames)
        last = {"f": frames[-1]}

        def fake_build(lf, cfg):
            try:
                last["f"] = next(seq)
            except StopIteration:
                pass
            return Inv(last["f"])

        # The poller swallows exceptions mid-poll so a lab blip does not kill a
        # run. That also hides a broken fake, so assert the seam really works
        # before relying on it.
        probe = fake_build(None, None)
        for attr in ("devices", "excluded", "pre_existing_phantom"):
            assert hasattr(probe, attr), f"fake inventory is missing {attr}"
        seq = iter(frames)
        last["f"] = frames[0]

        import isanity.inventory as inv_mod
        original = inv_mod.build
        mod.inventory_mod.build = fake_build
        try:
            return mod.wait_for(None, FakeConfig({"criteria.poll_interval_s": 0}),
                                frames[0], predicate, timeout_s=timeout, **kw)
        finally:
            mod.inventory_mod.build = original

    def test_settle_zero_stops_as_soon_as_everyone_is_good(self):
        """The fast path: no settle window means no extra polling."""
        run = self._run([[dev("1.10")], [dev("1.10")]], poller.connected_to("TEST"),
                        timeout=5, settle_s=0)
        self.assertEqual(run.polls, 1)
        self.assertTrue(run.timelines["1.10"].ok)

    def test_records_when_each_device_first_succeeded(self):
        bad = dev("1.10", ssid="other", ip="0.0.0.0")
        good = dev("1.10")
        run = self._run([[bad], [bad], [good]],
                        poller.connected_to("TEST"))
        timeline = run.timelines["1.10"]
        self.assertTrue(timeline.ok)
        self.assertIsNotNone(timeline.first_ok_s)
        self.assertGreaterEqual(timeline.samples, 3)

    def test_a_device_that_connects_then_drops_is_not_a_pass(self):
        # settle_s is what makes this detectable at all: without it the poller
        # stops the moment everyone is first good, and a device that drops a
        # second later is recorded as a clean pass. This is why the
        # configuration rows always pass a settle window.
        good, bad = dev("1.10"), dev("1.10", ssid="other", ip="0.0.0.0")
        run = self._run([[good], [bad], [bad]], poller.connected_to("TEST"),
                        timeout=0.05, settle_s=10)
        timeline = run.timelines["1.10"]
        self.assertTrue(timeline.flapped, "flapping must be recorded")
        self.assertFalse(timeline.ok, "a device that dropped again has not passed")

    def test_a_device_that_vanishes_is_reported_not_ignored(self):
        run = self._run([[dev("1.10")], []], poller.present(), timeout=0.05,
                        settle_s=10)
        self.assertIn("1.10", run.timelines)
        self.assertIn("no longer present", run.timelines["1.10"].last_reason)


class TestPollerPredicates(unittest.TestCase):
    def test_connected_requires_both_ssid_and_a_real_lease(self):
        p = poller.connected_to("TEST")
        self.assertTrue(p(dev("1.1"))[0])
        self.assertFalse(p(dev("1.1", ip="0.0.0.0"))[0])
        self.assertFalse(p(dev("1.1", ip="169.254.3.4"))[0])
        self.assertFalse(p(dev("1.1", ssid="OTHER"))[0])
        self.assertFalse(p(dev("1.1", phantom=True))[0])

    def test_wrong_ssid_reason_names_both_sides(self):
        ok, why = poller.connected_to("TEST")(dev("1.1", ssid="OTHER"))
        self.assertFalse(ok)
        self.assertIn("OTHER", why)
        self.assertIn("TEST", why)

    def test_disconnected_accepts_a_device_with_no_association(self):
        self.assertTrue(poller.disconnected()(dev("1.1", ssid="", ip=""))[0])
        self.assertFalse(poller.disconnected()(dev("1.1"))[0])


class TestKnownIssues(unittest.TestCase):
    def _failing_row(self):
        return TestResult(row=28, area="Controls", title="t", verdict=FAIL,
                          checks=[check("CP4", "w", "e", "a", False)])

    def test_a_listed_failure_is_downgraded_and_carries_its_ticket(self):
        k = known_issues.KnownIssues({28: {"jira": "WC-2086", "reason": "r"}})
        result = k.apply(self._failing_row())
        self.assertEqual(result.verdict, XFAIL)
        self.assertEqual(result.jira, "WC-2086")
        self.assertIn("WC-2086", result.checks[0].hint)

    def test_an_unexpected_pass_is_flagged_so_the_ticket_gets_closed(self):
        k = known_issues.KnownIssues({28: {"jira": "WC-2086", "reason": "r"}})
        passing = TestResult(row=28, area="c", title="t", verdict=PASS,
                             checks=[check("CP4", "w", "e", "a", True)])
        self.assertEqual(k.apply(passing).verdict, XPASS)

    def test_a_dry_run_never_claims_a_known_issue_is_fixed(self):
        k = known_issues.KnownIssues({28: {"jira": "WC-2086", "reason": "r"}})
        passing = TestResult(row=28, area="c", title="t", verdict=PASS,
                             checks=[check("CP4", "w", "e", "a", True)])
        out = k.apply(passing, claim_xpass=False)
        self.assertEqual(out.verdict, PASS)
        self.assertTrue(any("dry run" in n for n in out.notes))

    def test_an_unlisted_row_is_left_exactly_as_it_was(self):
        k = known_issues.KnownIssues({28: {"jira": "WC-2086"}})
        row = TestResult(row=13, area="c", title="t", verdict=FAIL,
                         checks=[check("CP1", "w", "e", "a", False)])
        self.assertEqual(k.apply(row).verdict, FAIL)
        self.assertEqual(k.apply(row).jira, "")


class TestPerfGates(unittest.TestCase):
    def test_a_missing_licence_is_not_valid(self):
        self.assertFalse(perf.LicenseState("false", None, {}).valid)

    def test_a_licence_with_no_expiry_date_is_not_valid(self):
        self.assertFalse(perf.LicenseState("true", None, {}).valid)

    def test_an_expired_licence_is_not_valid(self):
        self.assertFalse(perf.LicenseState("true", "2001-01-01T00:00:00", {}).valid)

    def test_a_current_licence_is_valid(self):
        self.assertTrue(perf.LicenseState("true", "2099-01-01T00:00:00", {}).valid)

    def test_the_message_says_what_to_fix(self):
        self.assertIn("no Interop test license",
                      perf.LicenseState("false", None, {}).describe())


class TestPerfSelection(unittest.TestCase):
    def test_resources_and_ports_are_paired_in_the_forms_own_format(self):
        resources, ports, skipped = perf.selection(
            [dev("1.30", port="1.30.wlan0"), dev("1.93", port="1.93.wlp2s0")])
        self.assertEqual(resources, "30,93")
        self.assertEqual(ports, "wlan0,wlp2s0")
        self.assertEqual(skipped, [])

    def test_a_device_with_no_resource_is_skipped_not_mistargeted(self):
        orphan = Device(resource_id="1.1.R9ZY30RD0KW", name="GalaxyTabA9",
                        os="android", adb_key="1.1.R9ZY30RD0KW", port="x.wlan0")
        resources, _ports, skipped = perf.selection([orphan])
        self.assertEqual(resources, "")
        self.assertEqual(len(skipped), 1)

    def test_instance_names_never_contain_characters_the_ui_rejects(self):
        name = perf.instance_name("thr", 29)
        self.assertNotIn(" ", name)
        self.assertNotIn("-", name)
        self.assertTrue(name.replace("_", "").isalnum())

    def test_a_download_payload_puts_the_rate_on_the_download_side(self):
        values, _ = perf.throughput_values(
            FakeConfig({"network.ssid": "S", "network.security": "wpa2-personal",
                        "network.password": "p"}),
            "inst", [dev("1.30")], "1.1.eth3", duration_min=1, rate_mbps=10)
        self.assertEqual(values["downloadrate"], 10_000_000)
        self.assertEqual(values["uploadrate"], "2560")
        self.assertEqual(values["duration"], 60)
        self.assertEqual(values["traffictype"], "lf_tcp")

    def test_device_selection_json_buckets_by_os(self):
        data = perf.mydatajson([dev("1.30", os="android", adb_key="1.1.AAA"),
                                dev("1.93", os="linux")])
        self.assertEqual(len(data["android"]), 1)
        self.assertEqual(len(data["other"]), 1)
        self.assertEqual(data["iphone"], [])


class TestJunitMapping(unittest.TestCase):
    """A blocked lab must not show up as a red test on a CI dashboard."""

    def test_blocked_rows_are_skipped_not_failed(self):
        import tempfile
        rows = [TestResult(row=29, area="Performance Test", title="t",
                           verdict=BLOCKED,
                           checks=[check("CP1", "licence", "valid", "missing",
                                         False, fail_verdict=BLOCKED)])]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "j.xml"
            report.write_junit(path, rows)
            xml = path.read_text()
        self.assertIn("<skipped", xml)
        self.assertNotIn("<failure", xml)
        self.assertIn('failures="0"', xml)


if __name__ == "__main__":
    unittest.main()


class TestJunitCounts(unittest.TestCase):
    """The header tally must match the elements actually emitted."""

    def test_header_counts_agree_with_the_body(self):
        import tempfile
        import xml.etree.ElementTree as ET
        rows = [TestResult(row=r, area="a", title="t", verdict=v,
                           checks=[check("CP1", "w", "e", "a",
                                         v in (PASS, XPASS),
                                         fail_verdict=v)])
                for r, v in enumerate([PASS, FAIL, BLOCKED, MANUAL, SKIP,
                                       XFAIL, ERROR], start=1)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "j.xml"
            report.write_junit(path, rows)
            root = ET.parse(path).getroot()
        self.assertEqual(int(root.attrib["tests"]), len(root.findall("testcase")))
        self.assertEqual(int(root.attrib["failures"]),
                         len(root.findall(".//failure")))
        self.assertEqual(int(root.attrib["skipped"]),
                         len(root.findall(".//skipped")))


class TestRebootPredicate(unittest.TestCase):
    """A correct reboot must not be reported as instability."""

    def test_a_device_still_up_has_not_rebooted_yet(self):
        p = poller.went_down_and_came_back(set())
        ok, why = p(dev("1.10", phantom=False))
        self.assertFalse(ok)
        self.assertIn("has not started rebooting", why)

    def test_it_accepts_only_after_the_device_was_seen_down(self):
        seen = set()
        p = poller.went_down_and_came_back(seen)
        self.assertFalse(p(dev("1.10", phantom=False))[0])   # still up
        self.assertFalse(p(dev("1.10", phantom=True))[0])    # rebooting
        self.assertTrue(p(dev("1.10", phantom=False))[0])    # back
        self.assertIn("1.10", seen)

    def test_a_device_that_never_drops_is_recorded(self):
        seen = set()
        p = poller.went_down_and_came_back(seen)
        for _ in range(5):
            p(dev("1.10", phantom=False))
        self.assertNotIn("1.10", seen,
                         "a device that never went down must not be marked rebooted")


class TestEvidenceAlwaysCaptured(unittest.TestCase):
    """Evidence capture lives in run_all, not in the rows.

    Regression guard: leaving it to each row left 15 of 20 rows with no raw
    capture at all, and the HTML report did not say so.
    """

    class _Ev:
        enabled = True

        def __init__(self):
            self.tags = []

        def snapshot(self, lf, tag):
            self.tags.append(tag)
            return [f"{tag}__ports.json"]

    class _Ctx:
        dry_run = True
        lf = None

        def __init__(self, ev):
            self.evidence = ev
            self.results = []

    def _run(self, case):
        from isanity.testcases.base import run_all
        ev = self._Ev()
        ctx = self._Ctx(ev)
        results = run_all([case], ctx)
        return ev, results[0]

    def test_before_and_after_for_a_row_that_runs(self):
        from isanity.testcases.base import TestCase
        from isanity.verdict import check

        class Row(TestCase):
            row, area, title = 1, "x", "t"

            def execute(self, ctx, result):
                result.checks.append(check("CP1", "w", "e", "a", True))

        ev, res = self._run(Row())
        self.assertEqual(ev.tags, ["tc1_before", "tc1_after"])
        self.assertIn("tc1_before__ports.json", res.evidence)
        self.assertIn("tc1_after__ports.json", res.evidence)

    def test_after_is_captured_even_when_the_row_raises(self):
        from isanity.testcases.base import TestCase

        class Boom(TestCase):
            row, area, title = 2, "x", "t"

            def execute(self, ctx, result):
                raise RuntimeError("kaboom")

        ev, res = self._run(Boom())
        self.assertEqual(ev.tags, ["tc2_before", "tc2_after"],
                         "the state a row died in is its most useful snapshot")
        self.assertEqual(res.verdict, "ERROR")

    def test_not_captured_for_a_row_that_never_ran(self):
        from isanity.testcases.base import TestCase
        from isanity.verdict import BLOCKED

        class Skipped(TestCase):
            row, area, title = 3, "x", "t"

            def applies(self, ctx):
                return False, BLOCKED, "no iOS in this rig"

            def execute(self, ctx, result):
                raise AssertionError("must not run")

        ev, res = self._run(Skipped())
        self.assertEqual(ev.tags, [], "nothing happened, so there is nothing to show")
        self.assertEqual(res.verdict, BLOCKED)

    def test_evidence_failure_is_noted_not_fatal(self):
        from isanity.testcases.base import TestCase
        from isanity.verdict import check

        class Dead:
            enabled = True

            def snapshot(self, lf, tag):
                raise OSError("disk full")

        class Row(TestCase):
            row, area, title = 4, "x", "t"

            def execute(self, ctx, result):
                result.checks.append(check("CP1", "w", "e", "a", True))

        ctx = self._Ctx(Dead())
        from isanity.testcases.base import run_all
        res = run_all([Row()], ctx)[0]
        self.assertEqual(res.verdict, "PASS", "evidence must never fail a row")
        self.assertTrue(any("not captured" in n for n in res.notes),
                        "but it must say so")


class TestRowSelection(unittest.TestCase):
    """--rows 99 used to select nothing, run nothing and exit 0."""

    def test_forms(self):
        from isanity.testcases import select
        self.assertEqual([c.row for c in select("19")], [19])
        self.assertEqual([c.row for c in select("13-15")], [13, 14, 15])
        self.assertEqual([c.row for c in select("13,19,25")], [13, 19, 25])
        self.assertEqual([c.row for c in select("13-15,25")], [13, 14, 15, 25])
        self.assertEqual(len(select("all")), len(select(None)))

    def test_unknown_row_is_rejected_not_dropped(self):
        from isanity.testcases import select, UnknownRows
        with self.assertRaises(UnknownRows):
            select("99")
        with self.assertRaises(UnknownRows):
            select("13-15,99")       # the silent-drop case

    def test_malformed_spec_is_rejected(self):
        from isanity.testcases import select
        for bad in ("abc", "13-", "1..5"):
            with self.assertRaises(ValueError):
                select(bad)

    def test_backwards_range_names_the_fix(self):
        from isanity.testcases import select
        with self.assertRaises(ValueError) as cm:
            select("15-13")
        self.assertIn("13-15", str(cm.exception))

    def test_area_filter(self):
        from isanity.testcases import select
        self.assertEqual([c.row for c in select("13-32", areas=["performance"])],
                         [29, 30, 31, 32])
        self.assertTrue(all(c.area == "Controls"
                            for c in select("13-32", areas=["controls"])))

    def test_area_and_rows_combine(self):
        from isanity.testcases import select
        self.assertEqual(
            [c.row for c in select("25-32", areas=["controls"])], [25, 26, 27, 28])

    def test_non_strict_still_drops(self):
        from isanity.testcases import select
        self.assertEqual([c.row for c in select("13,99", strict=False)], [13])


class TestTrackerReader(unittest.TestCase):
    """The spreadsheet can drive the run, so reading it must be exact."""

    @classmethod
    def setUpClass(cls):
        try:
            import openpyxl
        except ImportError:
            raise unittest.SkipTest("openpyxl not installed")
        import tempfile
        cls.tmp = tempfile.mkdtemp()
        cls.path = os.path.join(cls.tmp, "t.xlsx")
        wb = openpyxl.Workbook()
        ws = wb.active
        ws["C1"] = "title row"
        hdr = ["S.No", "Test Area", "Description", "Pre-Conditions",
               "Status", "Comments", "Jira ID", "Run"]
        for i, h in enumerate(hdr):
            ws.cell(2, 3 + i).value = h          # data starts at column C
        rows = [
            (13, "Configuration", "a", "", "FAIL", "", "", "x"),
            (14, "Configuration", "b", "", "BLOCKED", "", "", ""),
            (21, "Controls", "c", "", "FAIL", "", "", "YES"),
            (27, "Controls", "d", "", "PASS", "", "", ""),
            ("n/a", "", "junk row", "", "", "", "", ""),
        ]
        for r, row in enumerate(rows, start=3):
            for i, v in enumerate(row):
                ws.cell(r, 3 + i).value = v
        wb.save(cls.path)

    def test_finds_header_not_in_column_a(self):
        from isanity import tracker
        got = tracker.read(self.path)
        self.assertEqual([e["row"] for e in got], [13, 14, 21, 27],
                         "non-numeric S.No rows must be skipped")

    def test_run_column_markers(self):
        from isanity import tracker
        self.assertEqual(tracker.rows_marked(self.path), [13, 21],
                         "x and YES both count; blank does not")

    def test_status_filter(self):
        from isanity import tracker
        self.assertEqual(tracker.rows_with_status(self.path, ["FAIL"]), [13, 21])
        self.assertEqual(
            tracker.rows_with_status(self.path, ["fail", "blocked"]), [13, 14, 21])

    def test_area_filter(self):
        from isanity import tracker
        self.assertEqual(tracker.rows_in_area(self.path, ["controls"]), [21, 27])

    def test_missing_file_is_actionable(self):
        from isanity import tracker
        with self.assertRaises(tracker.TrackerError) as cm:
            tracker.read(os.path.join(self.tmp, "nope.xlsx"))
        self.assertIn("not found", str(cm.exception))

    def test_no_run_column_says_what_to_add(self):
        import openpyxl
        from isanity import tracker
        p = os.path.join(self.tmp, "norun.xlsx")
        wb = openpyxl.Workbook()
        ws = wb.active
        for i, h in enumerate(["S.No", "Test Area", "Status"]):
            ws.cell(1, 1 + i).value = h
        ws.cell(2, 1).value = 13
        wb.save(p)
        self.assertFalse(tracker.has_run_column(p))
        with self.assertRaises(tracker.TrackerError) as cm:
            tracker.rows_marked(p)
        self.assertIn("Run", str(cm.exception))
