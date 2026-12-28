"""Exception types for the interop sanity suite.

The split matters: ENV errors mean the lab is not in a fit state to be tested
and must never be reported as a product FAIL.
"""


class SanityError(Exception):
    """Base class for every error this suite raises."""


class ConfigError(SanityError):
    """Configuration is missing, malformed or contradictory. Not an ENV fault."""


class LabUnreachable(SanityError):
    """ENV: the manager did not answer. Tests become BLOCKED, never FAIL."""


class ApiError(SanityError):
    """The REST API answered, but with an error we cannot act on."""


class PreflightFailed(SanityError):
    """ENV: the pre-flight gate refused to start the run."""
