"""The testcase registry.

Rows map 1:1 onto the 'S.No' column of the release tracker spreadsheet, so a
run can write its verdicts straight back into the sheet.
"""

from . import configuration, controls, performance
from .base import Context, TestCase, run_all

ALL = configuration.CASES + controls.CASES + performance.CASES
BY_ROW = {c.row: c for c in ALL}


class UnknownRows(ValueError):
    """A selection named rows that do not exist. Never silently ignored:
    `--rows 99` used to select nothing, run nothing and exit 0, which reads
    exactly like a clean pass."""


def parse_rows(spec) -> set:
    """'13-15,19' -> {13,14,15,19}. Raises ValueError on anything malformed."""
    wanted = set()
    for part in str(spec).replace(" ", "").split(","):
        if not part:
            continue
        try:
            if "-" in part.lstrip("-"):
                lo, _, hi = part.partition("-")
                lo_i, hi_i = int(lo), int(hi)
                if hi_i < lo_i:
                    raise ValueError(
                        f"range '{part}' runs backwards; write {hi_i}-{lo_i}")
                wanted.update(range(lo_i, hi_i + 1))
            else:
                wanted.add(int(part))
        except ValueError as exc:
            if "runs backwards" in str(exc):
                raise
            raise ValueError(
                f"could not read '{part}' as a row or range. Use forms like "
                f"'19', '13-15', '13,19,25' or 'all'.") from None
    return wanted


def select(spec=None, include_destructive=True, include_slow=True,
           areas=None, strict=True):
    """Pick cases by a spec like '13-32', '13,19,25' or None for all.

    strict=True rejects rows that are not implemented, rather than quietly
    dropping them.
    """
    cases = list(ALL)
    if spec is not None and str(spec).strip().lower() not in ("all", "*"):
        wanted = parse_rows(spec)
        if strict:
            unknown = sorted(wanted - set(BY_ROW))
            if unknown:
                known = sorted(BY_ROW)
                raise UnknownRows(
                    "no testcase for row(s): %s. Implemented rows are %d-%d (%s)."
                    % (", ".join(map(str, unknown)), known[0], known[-1],
                       ", ".join(map(str, known))))
        cases = [c for c in cases if c.row in wanted]
    if areas:
        want = [a.strip().lower() for a in areas if a.strip()]
        cases = [c for c in cases if any(w in c.area.lower() for w in want)]
    if not include_destructive:
        cases = [c for c in cases if not c.destructive]
    if not include_slow:
        cases = [c for c in cases if not c.slow]
    return sorted(cases, key=lambda c: c.row)


__all__ = ["ALL", "BY_ROW", "select", "parse_rows", "UnknownRows",
           "run_all", "Context", "TestCase"]
