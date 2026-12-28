"""WP-OBS-003: platform SystemHealth aggregation (ARCH-OBS-HEALTH)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cap_observability.health import Check, health_report
from cap_observability.system_health import (
    Observation,
    Target,
    Watcher,
    load_targets,
    main,
    observe,
    snapshot,
    system_status,
)

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
ROOT = Path(__file__).resolve().parents[3]


def _report(status: str = "READY", capability: str | None = None) -> bytes:
    checks = [Check("api", "readiness", "REQUIRED", "READY")]
    if status == "UNAVAILABLE":
        checks = [Check("database", "dependency", "REQUIRED", "UNAVAILABLE")]
    if capability:
        checks.append(Check(capability, "capability", "DEGRADABLE", "DEGRADED"))
    return json.dumps(health_report("svc", "test-env", checks, now=NOW)).encode()


def _fetch(code: int, body: bytes) -> Any:
    def fetch(_url: str, _timeout: float) -> tuple[int, bytes]:
        return code, body

    return fetch


def _refused(_url: str, _timeout: float) -> tuple[int, bytes]:
    raise ConnectionRefusedError("refused")


HTTP = Target("svc", "REQUIRED", "http", url="http://svc/healthz")


def test_a_conforming_surface_is_taken_as_reported_with_capabilities() -> None:
    seen = observe(HTTP, fetch=_fetch(200, _report(capability="rca")))
    assert (seen.status, seen.capabilities) == ("DEGRADED", {"rca": "DEGRADED"})


def test_a_503_from_a_conforming_surface_is_its_unavailable_report() -> None:
    seen = observe(HTTP, fetch=_fetch(503, _report("UNAVAILABLE")))
    assert seen.status == "UNAVAILABLE"
    assert seen.detail == "HTTP 503: UNAVAILABLE"


@pytest.mark.parametrize(
    "fetch",
    [
        _refused,
        _fetch(200, b"OK"),
        _fetch(200, b'{"status": "READY"}'),
        _fetch(200, b'{"schema": "cap.health/v1", "status": "GREEN", "checks": []}'),
    ],
)
def test_unreachable_or_nonconforming_surfaces_are_unavailable(fetch: Any) -> None:
    assert observe(HTTP, fetch=fetch).status == "UNAVAILABLE"


def test_a_not_live_report_is_unavailable() -> None:
    body = json.loads(_report())
    body["live"] = False
    assert (
        observe(HTTP, fetch=_fetch(200, json.dumps(body).encode())).status
        == "UNAVAILABLE"
    )


DOCKER = Target("worker", "REQUIRED", "docker", container="c")


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ({"Running": True, "Health": {"Status": "healthy"}}, "READY"),
        ({"Running": True, "Health": {"Status": "starting"}}, "DEGRADED"),
        ({"Running": True, "Health": {"Status": "unhealthy"}}, "UNAVAILABLE"),
        ({"Running": False, "Status": "exited"}, "UNAVAILABLE"),
        (None, "UNAVAILABLE"),
        ({"Running": True}, "NO_DATA"),  # no health check defined: not proof of health
    ],
)
def test_container_health_maps_to_the_three_states(
    state: dict[str, Any] | None, expected: str
) -> None:
    assert observe(DOCKER, inspect=lambda _c: state).status == expected


def test_an_unreadable_container_state_is_no_data_not_healthy() -> None:
    def broken(_container: str) -> None:
        raise OSError("docker not reachable")

    assert observe(DOCKER, inspect=broken).status == "NO_DATA"


def test_a_deployable_without_a_surface_is_no_data() -> None:
    assert observe(Target("vision", "DEGRADABLE", "none")).status == "NO_DATA"


def _obs(criticality: str, status: str) -> Observation:
    return Observation("d", criticality, status, "")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ([("REQUIRED", "READY"), ("OPTIONAL", "UNAVAILABLE")], "READY"),
        ([("REQUIRED", "READY"), ("DEGRADABLE", "UNAVAILABLE")], "DEGRADED"),
        ([("REQUIRED", "DEGRADED")], "DEGRADED"),
        ([("REQUIRED", "UNAVAILABLE"), ("REQUIRED", "NO_DATA")], "UNAVAILABLE"),
        ([("REQUIRED", "NO_DATA"), ("DEGRADABLE", "DEGRADED")], "NO_DATA"),
        ([("DEGRADABLE", "NO_DATA")], "DEGRADED"),
    ],
)
def test_system_status_rule(items: list[tuple[str, str]], expected: str) -> None:
    assert system_status([_obs(c, s) for c, s in items]) == expected


def test_watcher_records_each_transition_once_with_its_time() -> None:
    targets = [HTTP]
    watcher = Watcher()
    up = snapshot(
        "e", targets, fetch=_fetch(200, _report(capability="rca")), clock=lambda: NOW
    )
    first = watcher.update(up, NOW)
    assert {(t.subject, t.previous, t.current) for t in first} == {
        ("system", None, "DEGRADED"),
        ("svc", None, "DEGRADED"),
        ("svc/rca", None, "DEGRADED"),
    }
    assert watcher.update(up, NOW + timedelta(seconds=5)) == []
    down = snapshot("e", targets, fetch=_refused, clock=lambda: NOW)
    later = NOW + timedelta(seconds=10)
    changes = watcher.update(down, later)
    assert [(t.subject, t.current) for t in changes] == [
        ("svc", "UNAVAILABLE"),
        ("system", "UNAVAILABLE"),
        (
            "svc/rca",
            "NO_DATA",
        ),  # a capability that stops reporting is not still healthy
    ]
    assert all(t.observed_at == later for t in changes)


def test_targets_resolve_variables_and_fail_on_unresolved(tmp_path: Path) -> None:
    path = tmp_path / "t.json"
    path.write_text(
        json.dumps(
            {
                "schema": "cap.health-targets/v1",
                "environment": "e",
                "targets": [
                    {
                        "deployable": "a",
                        "criticality": "REQUIRED",
                        "probe": "http",
                        "url": "http://127.0.0.1:${PORT}/healthz",
                    },
                    {
                        "deployable": "b",
                        "criticality": "REQUIRED",
                        "probe": "docker",
                        "container": "${PROJECT}-b-1",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    _, targets = load_targets(path, {"PORT": "1", "PROJECT": "p"})
    assert [t.url or t.container for t in targets] == [
        "http://127.0.0.1:1/healthz",
        "p-b-1",
    ]
    with pytest.raises(ValueError, match="unresolved"):
        load_targets(path, {"PORT": "1"})


def test_the_platform_targets_cover_every_mandatory_deployable() -> None:
    from cap_observability.coverage import MANDATORY

    _, targets = load_targets(
        ROOT / "infra/observability/health_targets.json",
        {"CAP_CORE_PORT": "1", "CAP_UI_PORT": "2", "CAP_COMPOSE_PROJECT": "p"},
    )
    names = {t.deployable for t in targets}
    assert set(MANDATORY) <= names
    assert all(t.probe != "none" or t.criticality != "REQUIRED" for t in targets)


def test_cli_snapshot_exit_code_follows_system_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "t.json"
    path.write_text(
        json.dumps(
            {
                "schema": "cap.health-targets/v1",
                "environment": "e",
                "targets": [
                    {"deployable": "v", "criticality": "REQUIRED", "probe": "none"}
                ],
            }
        ),
        encoding="utf-8",
    )
    assert main([str(path)]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "NO_DATA"
    assert main([str(tmp_path / "missing.json")]) == 2
