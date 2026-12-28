"""Verdicts and checkpoints.

A testcase is not a boolean. Every tracker row is decided by a list of named
checkpoints, each of which records what was expected, what was actually seen,
and what to do about it. The run prints those checkpoints whether it passes or
fails, so a red result never needs an AI (or the person who wrote the script)
to interpret it.

Verdict meanings -- the distinction that matters most is FAIL vs BLOCKED:

  PASS     the product did what the tracker row says it should
  FAIL     the product did not. This is a defect; raise it.
  BLOCKED  the environment stopped us testing (lab down, no license, no
           device of that OS present). NOT a product defect. Never report
           a BLOCKED row as a FAIL in the tracker.
  XFAIL    it failed, and it is a known open issue. Carries the Jira id.
  XPASS    a known issue did NOT reproduce -- go check whether it is fixed.
  MANUAL   everything a script can check is green, but the row's final
           judgement needs a human eye (screen mirroring is the only one).
  SKIP     deliberately out of scope for this run.
  ERROR    the harness itself broke. A bug in these scripts, not in the product.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

PASS = "PASS"
FAIL = "FAIL"
BLOCKED = "BLOCKED"
XFAIL = "XFAIL"
XPASS = "XPASS"
MANUAL = "MANUAL"
SKIP = "SKIP"
ERROR = "ERROR"

# Worst-wins ordering used to roll checkpoints up into a row verdict.
_SEVERITY = {SKIP: 0, XFAIL: 1, PASS: 2, MANUAL: 3, XPASS: 4, BLOCKED: 5,
             FAIL: 6, ERROR: 7}

_GLYPH = {PASS: "PASS ", FAIL: "FAIL ", BLOCKED: "BLOCK", XFAIL: "XFAIL",
          XPASS: "XPASS", SKIP: "SKIP ", ERROR: "ERROR", MANUAL: "MANUL"}


@dataclass
class Check:
    """One checkpoint inside a testcase."""

    id: str                 # "CP1"
    what: str               # what is being checked, in plain words
    expected: str
    actual: str
    verdict: str
    hint: str = ""          # what to do when this one is red
    data: dict = field(default_factory=dict)   # machine-readable detail

    @property
    def glyph(self) -> str:
        return _GLYPH.get(self.verdict, self.verdict)

    def lines(self, indent="    ") -> list:
        out = [f"{indent}[{self.glyph}] {self.id}  {self.what}",
               f"{indent}        expected: {self.expected}",
               f"{indent}        actual  : {self.actual}"]
        if self.hint and self.verdict in (FAIL, BLOCKED, ERROR, XFAIL, XPASS):
            out.append(f"{indent}        -> {self.hint}")
        return out


def check(cid, what, expected, actual, ok, hint="", data=None,
          fail_verdict=FAIL) -> Check:
    """Build a Check from a boolean. fail_verdict lets ENV problems say BLOCKED."""
    return Check(id=cid, what=what, expected=str(expected), actual=str(actual),
                 verdict=PASS if ok else fail_verdict, hint=hint, data=data or {})


def roll_up(checks) -> str:
    """Worst checkpoint wins. No checkpoints at all is an ERROR, not a pass."""
    if not checks:
        return ERROR
    worst = max(checks, key=lambda c: _SEVERITY.get(c.verdict, 6))
    return worst.verdict


@dataclass
class TestResult:
    """The outcome of one tracker row."""

    row: int
    area: str
    title: str
    verdict: str = SKIP
    checks: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    jira: str = ""
    started: float = 0.0
    duration_s: float = 0.0
    evidence: list = field(default_factory=list)
    actions: list = field(default_factory=list)   # what we sent to the lab

    @property
    def counts(self) -> dict:
        out = {}
        for c in self.checks:
            out[c.verdict] = out.get(c.verdict, 0) + 1
        return out

    @property
    def one_line_reason(self) -> str:
        """The first thing that went wrong, for the tracker Comments column."""
        for c in self.checks:
            if c.verdict in (FAIL, BLOCKED, ERROR, XFAIL, MANUAL):
                return f"{c.id}: {c.actual}"
        return ""

    def report(self) -> str:
        head = (f"TC {self.row:>2}  [{_GLYPH.get(self.verdict, self.verdict)}]  "
                f"{self.title}")
        lines = [head, f"      area: {self.area}   took {self.duration_s:.1f}s"]
        if self.jira:
            lines.append(f"      jira: {self.jira}")
        for action in self.actions:
            lines.append(f"      sent: {action}")
        for c in self.checks:
            lines.extend(c.lines(indent="      "))
        for n in self.notes:
            lines.append(f"      note: {n}")
        return "\n".join(lines)


class Timer:
    def __init__(self, result: TestResult):
        self.result = result

    def __enter__(self):
        self.result.started = time.time()
        return self.result

    def __exit__(self, *exc):
        self.result.duration_s = time.time() - self.result.started
        return False
