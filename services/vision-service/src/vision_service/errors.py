"""Input rejection errors shared by request parsing and the Oracle-taint guard."""

from __future__ import annotations


class RequestError(ValueError):
    """The request is malformed or outside Vision's accepted input; names fields only."""


class OracleTaintError(RequestError):
    """The input could carry Oracle/evaluator taint (FR-VIS-013); never inferred on.

    Messages name fields and policy only, never field values.
    """
