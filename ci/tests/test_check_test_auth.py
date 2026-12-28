"""Zero test-auth uses check (WP-SEC-006, TEST-SEC-006-002)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import check_test_auth as cta
import pytest

ROOT = Path(__file__).resolve().parents[2]


def report(detail: str = "disabled; uses=0", status: str = "READY") -> dict[str, Any]:
    return {
        "schema": "cap.health/v1",
        "service": "operations-bff",
        "environment": "demo",
        "status": "READY",
        "live": True,
        "checks": [
            {"name": "session", "status": "READY"},
            {"name": "test_auth", "status": status, "detail": detail},
        ],
    }


def test_canonical_composition_sets_no_test_auth() -> None:
    assert (
        cta.compose_violations((ROOT / "infra/compose/compose.yaml").read_text()) == []
    )
    assert cta.main(["--compose", str(ROOT / "infra/compose/compose.yaml")]) == 0


@pytest.mark.parametrize(
    "line",
    [
        "      OPERATIONS_BFF_TEST_AUTH: '1'",
        "      - OPERATIONS_BFF_TEST_AUTH=1",
        "      CAP_TESTAUTH: on",
    ],
)
def test_any_test_auth_variable_in_compose_is_a_violation(line: str) -> None:
    assert cta.compose_violations(f"services:\n  bff:\n    environment:\n{line}\n")


def test_comments_are_not_settings() -> None:
    assert cta.compose_violations("    # OPERATIONS_BFF_TEST_AUTH is refused\n") == []


def test_zero_uses_passes_and_writes_evidence(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(report())))
    out = tmp_path / "usage.json"
    assert cta.main(["--health", "-", "--evidence", str(out)]) == 0
    record = json.loads(out.read_text())
    assert record["schema"] == "cap.test-auth-usage/v1"
    assert (record["test_auth_uses"], record["result"]) == (0, "PASS")


@pytest.mark.parametrize(
    ("detail", "status"),
    [
        ("ENABLED bounded test mode (CI_EPHEMERAL); uses=0", "DEGRADED"),
        ("ENABLED bounded test mode (CI_EPHEMERAL); uses=3", "DEGRADED"),
        ("disabled; uses=1", "READY"),
    ],
)
def test_enabled_or_used_test_auth_fails(
    tmp_path: Path, detail: str, status: str
) -> None:
    path = tmp_path / "health.json"
    path.write_text(json.dumps(report(detail, status)))
    out = tmp_path / "usage.json"
    assert cta.main(["--health", str(path), "--evidence", str(out)]) == 1
    assert json.loads(out.read_text())["result"] == "FAIL"


def test_missing_check_is_unknown_not_pass(tmp_path: Path) -> None:
    body = report()
    body["checks"] = body["checks"][:1]
    path = tmp_path / "health.json"
    path.write_text(json.dumps(body))
    assert cta.main(["--health", str(path)]) == 1


@pytest.mark.parametrize("raw", ["not json", json.dumps({"schema": "other"})])
def test_unreadable_input_exits_2(tmp_path: Path, raw: str) -> None:
    path = tmp_path / "health.json"
    path.write_text(raw)
    assert cta.main(["--health", str(path)]) == 2
    assert cta.main(["--health", str(tmp_path / "missing.json")]) == 2
