"""Known-issue (XFAIL) handling.

A tracker row that is already failing against an open Jira must not keep
turning the suite red -- but it must not silently pass either. A row listed
here is downgraded FAIL -> XFAIL, carrying the Jira id. If it unexpectedly
passes, it is reported XPASS so somebody goes and closes the ticket.
"""

from __future__ import annotations

from pathlib import Path

from .config import CONFIG_DIR, _find, _read_structured
from .verdict import FAIL, PASS, XFAIL, XPASS


class KnownIssues:
    def __init__(self, entries=None):
        # row -> {"jira": ..., "reason": ..., "checks": [ids] or None (all)}
        self.by_row = {int(k): v for k, v in (entries or {}).items()}

    def __contains__(self, row):
        return int(row) in self.by_row

    def get(self, row):
        return self.by_row.get(int(row))

    def apply(self, result, claim_xpass=True):
        """Rewrite a result in place against the known-issue list."""
        entry = self.get(result.row)
        if not entry:
            return result
        jira = entry.get("jira", "")
        reason = entry.get("reason", "known open issue")
        only = entry.get("checks")
        result.jira = jira

        touched = False
        for c in result.checks:
            if only and c.id not in only:
                continue
            if c.verdict == FAIL:
                c.verdict = XFAIL
                c.hint = f"known issue {jira}: {reason}".strip()
                touched = True

        if touched:
            result.verdict = XFAIL
            result.notes.append(f"Downgraded to XFAIL against {jira} -- {reason}")
        elif result.verdict == PASS and claim_xpass:
            result.verdict = XPASS
            result.notes.append(
                f"Expected to fail against {jira} but it passed. "
                f"Re-test by hand and close the ticket if it is genuinely fixed.")
        elif result.verdict == PASS:
            result.notes.append(
                f"Known issue {jira} did not fail here, but this was a dry run -- "
                f"that is not evidence it is fixed.")
        return result


def load(path=None) -> KnownIssues:
    """Read config/known_issues.yaml (or .json). Missing file = no known issues."""
    stem = Path(path) if path else (CONFIG_DIR / "known_issues")
    found = _find(stem) if not path else (stem if stem.exists() else None)
    if not found:
        return KnownIssues({})
    data = _read_structured(found) or {}
    return KnownIssues(data.get("rows", data))
