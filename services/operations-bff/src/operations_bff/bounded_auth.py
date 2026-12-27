"""Bounded test-auth mode and its prohibition in formal runs (WP-SEC-006).

FR-SEC-008 / NFR-SEC-006 (02 "Demo/Local": auth bypass is permitted only for
bounded unit/component tests; 01 Item 52 #87-90: test-auth is explicit, never
invisible, prohibited in formal Integration/E2E and visibly marked).

Test-auth is a deliberate object a test harness constructs, never a flag the
shipped service honours: its constructor refuses the formal environment
classes, it counts every authentication it performs, and while it exists every
response carries ``X-CAP-Test-Auth`` and the health report shows it. The
shipped entrypoint refuses to start when test-auth is requested in a formal
environment and has no test-auth adapter to enable anywhere else.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping

FORMAL_CLASSES = frozenset({"INTEGRATION", "EVALUATION", "DEMO"})
PERMITTED_CLASSES = frozenset({"LOCAL", "CI_EPHEMERAL"})
REQUEST_VARIABLE = "OPERATIONS_BFF_TEST_AUTH"
MARKER_HEADER = "X-CAP-Test-Auth"


class TestAuthRefused(RuntimeError):
    """Test-auth was requested where it is prohibited."""

    __test__ = False  # not a pytest test class


class BoundedTestAuth:
    """An explicit, counted test-auth mode for LOCAL and CI_EPHEMERAL only."""

    __test__ = False

    def __init__(self, environment_class: str, purpose: str) -> None:
        if environment_class not in PERMITTED_CLASSES:
            raise TestAuthRefused(
                f"test-auth is prohibited in {environment_class or 'an unnamed'} "
                "environments (FR-SEC-008); permitted only in "
                + ", ".join(sorted(PERMITTED_CLASSES))
            )
        if not purpose.strip():
            raise TestAuthRefused("test-auth needs an explicit purpose")
        self.environment_class = environment_class
        self.purpose = purpose
        self._uses = 0
        self._lock = threading.Lock()

    @property
    def uses(self) -> int:
        return self._uses

    def record_use(self) -> None:
        with self._lock:
            self._uses += 1


def refuse_requested_test_auth(environ: Mapping[str, str]) -> None:
    """Startup guard for the shipped entrypoint.

    Any request for test-auth (the variable set to any value) stops a formal
    environment from starting; elsewhere it stops too, because the shipped
    service has no test-auth adapter: only a test harness may construct one.
    """
    if REQUEST_VARIABLE not in environ:
        return
    environment_class = environ.get("CAP_ENVIRONMENT_CLASS", "LOCAL")
    if environment_class in FORMAL_CLASSES:
        raise TestAuthRefused(
            f"{REQUEST_VARIABLE} is set in a formal {environment_class} "
            "environment: test-auth is prohibited in formal runs (FR-SEC-008)"
        )
    raise TestAuthRefused(
        f"{REQUEST_VARIABLE} is set but the shipped service has no test-auth "
        "adapter; bounded test-auth exists only in test harnesses"
    )
