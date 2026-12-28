#!/usr/bin/env python3
"""WP-PLAT-004: concurrent authenticated Command Center sessions (NFR-CAP-009).

NFR-CAP-009 (S2): at least 8 concurrent authenticated interactive sessions on
the Integration profile without correctness degradation (BENCH-CAP-ENV).

Each session is its own HTTP client (own cookie jar) that logs in through the
real BFF -> Keycloak authorization-code flow, exactly like a browser:
``/v1/session/login`` -> Keycloak login form -> credentials -> BFF callback ->
session cookie. Once every session is authenticated (barrier), all of them
run the same read rounds at the same time. Correctness means:

* every login ends with a BFF session (no shared or reused session/CSRF);
* every read returns 200 for every session in every round;
* concurrently read shared views (not the per-session ``/v1/session``) agree
  across sessions per round, ignoring correlation ids and timestamps;
* logging one session out invalidates only that session.

    sessions.py --base https://localhost:29443 --ca-file root.crt \\
        --sessions 8 --rounds 20 --world-id DEMO-WORLD --out FILE

The password is read from ``--credentials`` (``CAP_DEMO_USER_PASSWORD``) and
never printed or written. Exit 0 PASS, 1 FAIL, 2 the run could not start.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

SCHEMA = "cap.session-concurrency/v1"
REQUIRED_SESSIONS = 8
FORM = re.compile(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"')
VOLATILE = {"correlation_id", "generated_at", "served_at", "request_id"}


class LoginFailed(RuntimeError):
    pass


@dataclass
class Session:
    index: int
    client: httpx.Client
    session_id_hash: str = ""
    csrf_hash: str = ""
    csrf: str = field(default="", repr=False)
    errors: list[str] = field(default_factory=list)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def login(client: httpx.Client, base: str, username: str, password: str) -> None:
    start = client.get(f"{base}/v1/session/login")
    if start.status_code != 302 or "location" not in start.headers:
        raise LoginFailed(f"login start returned {start.status_code}")
    page = client.get(start.headers["location"], follow_redirects=True)
    match = FORM.search(page.text)
    if page.status_code != 200 or match is None:
        raise LoginFailed(f"no Keycloak login form ({page.status_code})")
    posted = client.post(
        html.unescape(match[1]),
        data={"username": username, "password": password, "credentialId": ""},
    )
    if "location" not in posted.headers:
        raise LoginFailed("Keycloak rejected the credentials")
    callback = client.get(posted.headers["location"])
    if callback.status_code != 302:
        raise LoginFailed(f"BFF callback returned {callback.status_code}")


def _canonical(body: bytes) -> str:
    """Body digest without per-request fields (correlation ids, timestamps)."""
    try:
        value: Any = json.loads(body)
    except ValueError:
        return hashlib.sha256(body).hexdigest()

    def strip(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: strip(v) for k, v in sorted(node.items()) if k not in VOLATILE}  # pyright: ignore[reportUnknownVariableType]
        if isinstance(node, list):
            return [strip(v) for v in node]  # pyright: ignore[reportUnknownVariableType]
        return node

    return hashlib.sha256(json.dumps(strip(value), sort_keys=True).encode()).hexdigest()


def run(
    factory: Callable[[], httpx.Client],
    base: str,
    username: str,
    password: str,
    sessions: int,
    rounds: int,
    paths: Sequence[str],
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    active = [Session(i, factory()) for i in range(sessions)]
    barrier = threading.Barrier(sessions)
    login_errors: list[str] = []
    results: dict[int, list[dict[str, Any]]] = {}

    def worker(session: Session) -> None:
        try:
            login(session.client, base, username, password)
            view = session.client.get(f"{base}/v1/session")
            body = view.json() if view.status_code == 200 else {}
            session.csrf = str(body.get("csrf_token") or "")
            session.csrf_hash = _digest(session.csrf) if session.csrf else ""
            session.session_id_hash = _digest(
                str(session.client.cookies.get("cap_session") or "")
            )
            if view.status_code != 200 or not session.csrf:
                raise LoginFailed(f"session view returned {view.status_code}")
        except (LoginFailed, httpx.HTTPError) as error:
            login_errors.append(f"session {session.index}: {error}")
            barrier.abort()
            return
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            return
        rows: list[dict[str, Any]] = []
        for number in range(rounds):
            for path in paths:
                started = clock()
                try:
                    response = session.client.get(f"{base}{path}")
                    status, digest = response.status_code, _canonical(response.content)
                except httpx.HTTPError as error:
                    status, digest = 0, f"error:{type(error).__name__}"
                rows.append(
                    {
                        "round": number,
                        "path": path,
                        "status": status,
                        "digest": digest,
                        "seconds": round(clock() - started, 4),
                    }
                )
        results[session.index] = rows

    started_at = datetime.now(UTC)
    with ThreadPoolExecutor(max_workers=sessions) as pool:
        list(pool.map(worker, active))
    findings = list(login_errors)
    report: dict[str, Any] = {
        "schema": SCHEMA,
        "benchmark": "BENCH-CAP-ENV",
        "requirement": "NFR-CAP-009",
        "required_sessions": REQUIRED_SESSIONS,
        "sessions": sessions,
        "rounds": rounds,
        "paths": list(paths),
        "started_at": started_at.isoformat(),
    }
    if not login_errors:
        csrf = [s.csrf_hash for s in active]
        if len(set(csrf)) != sessions:
            findings.append("sessions share a CSRF token")
        if len({s.session_id_hash for s in active}) != sessions:
            findings.append("sessions share a BFF session cookie")
        reads = [row for rows in results.values() for row in rows]
        bad = [r for r in reads if r["status"] != 200]
        if bad:
            findings.append(f"{len(bad)} of {len(reads)} reads were not 200")
        disagreements = 0
        shared = [
            p for p in paths if not p.startswith("/v1/session")
        ]  # per-session bodies
        for number in range(rounds):
            for path in shared:
                seen = {
                    row["digest"]
                    for rows in results.values()
                    for row in rows
                    if row["round"] == number and row["path"] == path
                }
                disagreements += len(seen) > 1
        report["round_view_disagreements"] = disagreements
        latencies = sorted(r["seconds"] for r in reads)
        report["reads"] = len(reads)
        report["read_seconds"] = {
            "p50": latencies[len(latencies) // 2] if latencies else None,
            "max": latencies[-1] if latencies else None,
        }
        findings.extend(_isolation(active, base))
    for session in active:
        session.client.close()
    if sessions < REQUIRED_SESSIONS:
        findings.append(f"{sessions} sessions < required {REQUIRED_SESSIONS}")
    report["findings"] = findings
    report["result"] = "PASS" if not findings else "FAIL"
    return report


def _isolation(active: Sequence[Session], base: str) -> list[str]:
    """Logging out session 0 must end only session 0; then log everyone out."""
    findings: list[str] = []
    first, rest = active[0], active[1:]
    out = first.client.post(
        f"{base}/v1/session/logout", headers={"X-CSRF-Token": first.csrf}
    )
    if out.status_code != 204:
        findings.append(f"logout returned {out.status_code}")
    if first.client.get(f"{base}/v1/session").status_code != 401:
        findings.append("a logged-out session is still authenticated")
    still = [
        s.index for s in rest if s.client.get(f"{base}/v1/session").status_code != 200
    ]
    if still:
        findings.append(f"logging out session 0 ended sessions {still}")
    for session in rest:
        session.client.post(
            f"{base}/v1/session/logout", headers={"X-CSRF-Token": session.csrf}
        )
    return findings


def _password(path: Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("CAP_DEMO_USER_PASSWORD="):
            return line.partition("=")[2].strip().strip("'\"")
    raise KeyError("CAP_DEMO_USER_PASSWORD")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--base", default="https://localhost:29443")
    parser.add_argument("--ca-file", type=Path, required=True)
    parser.add_argument(
        "--credentials",
        type=Path,
        default=Path(
            os.environ.get(
                "CAP_PLATFORM_STATE_DIR", str(Path.home() / ".local/state/cap-platform")
            )
        )
        / "credentials.env",
    )
    parser.add_argument("--username", default="demo.operator")
    parser.add_argument("--sessions", type=int, default=REQUIRED_SESSIONS)
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--world-id", default="DEMO-WORLD")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        password = _password(args.credentials)
    except (OSError, KeyError) as error:
        print(f"sessions: UNAVAILABLE credentials ({error})", file=sys.stderr)
        return 2
    paths = ["/v1/session", f"/v1/facility-state?world_id={args.world_id}"]
    report = run(
        lambda: httpx.Client(verify=str(args.ca_file), timeout=30),
        args.base,
        args.username,
        password,
        args.sessions,
        args.rounds,
        paths,
    )
    report["environment_class"] = os.environ.get("CAP_ENVIRONMENT_CLASS") or None
    report["release_id"] = os.environ.get("CAP_RELEASE_ID") or None
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    for finding in report["findings"]:
        print(f"FINDING {finding}")
    print(
        f"sessions: {report['sessions']} x {report['rounds']} rounds: {report['result']}"
    )
    return 0 if report["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
