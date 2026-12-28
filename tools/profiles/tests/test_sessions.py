"""WP-PLAT-004 / NFR-CAP-009: concurrent authenticated session harness."""

from __future__ import annotations

import itertools
import json
import sys
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sessions import REQUIRED_SESSIONS, main, run  # noqa: E402

BASE = "https://bff.test"
SECRET = "pw-" + "Zq8vT2mWx9LkP4rN7s"
PATHS = ["/v1/session", "/v1/facility-state?world_id=W"]


class FakePlatform:
    """BFF + Keycloak authorization-code flow with per-cookie sessions."""

    def __init__(
        self, *, share_csrf: bool = False, logout_all: bool = False, flaky: int = 0
    ) -> None:
        self.lock = threading.Lock()
        self.sessions: dict[str, str] = {}
        self.counter = itertools.count()
        self.share_csrf = share_csrf
        self.logout_all = logout_all
        self.flaky = flaky
        self.concurrent = 0
        self.peak = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        url, path = request.url, request.url.path
        cookie = request.headers.get("cookie", "")
        sid = next(
            (
                c.split("=", 1)[1]
                for c in cookie.split("; ")
                if c.startswith("cap_session=")
            ),
            None,
        )
        if path == "/v1/session/login":
            return httpx.Response(
                302,
                headers={
                    "location": f"{BASE}/realms/r/auth?state=S",
                    "set-cookie": "cap_login=B; Path=/v1/session",
                },
            )
        if path == "/realms/r/auth":
            return httpx.Response(
                200,
                text=f'<form id="kc-form-login" action="{BASE}/realms/r/login-actions?x=1&amp;y=2">',
            )
        if path == "/realms/r/login-actions":
            assert url.params["y"] == "2"
            form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
            if form.get("password") != SECRET:
                return httpx.Response(200, text="Invalid username or password.")
            return httpx.Response(
                302, headers={"location": f"{BASE}/v1/session/callback?code=C&state=S"}
            )
        if path == "/v1/session/callback":
            assert "cap_login=B" in cookie
            with self.lock:
                new = f"s{next(self.counter)}"
                self.sessions[new] = "shared" if self.share_csrf else f"csrf-{new}"
            return httpx.Response(
                302,
                headers={"location": "/", "set-cookie": f"cap_session={new}; Path=/"},
            )
        with self.lock:
            csrf = self.sessions.get(sid or "")
        if csrf is None:
            return httpx.Response(401, json={"error": "unauthenticated"})
        if path == "/v1/session":
            return httpx.Response(
                200, json={"csrf_token": csrf, "actor": {"actor_id": "u"}}
            )
        if path == "/v1/session/logout":
            assert request.headers["x-csrf-token"] == csrf
            with self.lock:
                if self.logout_all:
                    self.sessions.clear()
                else:
                    self.sessions.pop(sid or "", None)
            return httpx.Response(204)
        if path == "/v1/facility-state":
            with self.lock:
                self.concurrent += 1
                self.peak = max(self.peak, len(self.sessions))
                fail = self.flaky > 0
                self.flaky -= fail
                self.concurrent -= 1
            if fail:
                return httpx.Response(503, json={"error": "unavailable"})
            return httpx.Response(
                200, json={"world_id": "W", "revision": 7, "correlation_id": sid}
            )
        return httpx.Response(404)

    def factory(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def _run(
    platform: FakePlatform, password: str = SECRET, sessions: int = REQUIRED_SESSIONS
) -> dict[str, Any]:
    return run(platform.factory, BASE, "demo.operator", password, sessions, 5, PATHS)


def test_eight_isolated_sessions_pass() -> None:
    platform = FakePlatform()
    report = _run(platform)
    assert report["findings"] == [] and report["result"] == "PASS"
    assert report["sessions"] == 8 and report["reads"] == 8 * 5 * len(PATHS)
    assert report["round_view_disagreements"] == 0  # correlation ids ignored
    assert platform.peak == 8 and platform.sessions == {}  # all logged out at the end
    assert SECRET not in json.dumps(report)


@pytest.mark.parametrize(
    ("platform", "fragment"),
    [
        (FakePlatform(share_csrf=True), "sessions share a CSRF token"),
        (FakePlatform(logout_all=True), "logging out session 0 ended sessions"),
        (FakePlatform(flaky=3), "3 of 80 reads were not 200"),
    ],
)
def test_degradation_is_a_finding(platform: FakePlatform, fragment: str) -> None:
    report = _run(platform)
    assert report["result"] == "FAIL"
    assert any(fragment in f for f in report["findings"]), report["findings"]


def test_rejected_credentials_fail_without_leaking() -> None:
    wrong = "wrong-" + "pw-123"
    report = _run(FakePlatform(), wrong)
    assert report["result"] == "FAIL"
    assert any("Keycloak rejected the credentials" in f for f in report["findings"])
    assert wrong not in json.dumps(report)


def test_fewer_than_eight_sessions_never_pass() -> None:
    report = _run(FakePlatform(), sessions=4)
    assert report["result"] == "FAIL"
    assert "4 sessions < required 8" in report["findings"]


def test_cli_requires_the_credential(tmp_path: Path) -> None:
    creds = tmp_path / "credentials.env"
    creds.write_text("OTHER=1\n", encoding="utf-8")
    ca = tmp_path / "ca.crt"
    ca.write_text("", encoding="utf-8")
    code = main(
        [
            "--ca-file",
            str(ca),
            "--credentials",
            str(creds),
            "--out",
            str(tmp_path / "o.json"),
        ]
    )
    assert code == 2
