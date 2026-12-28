"""WP-OBJ-002: scheduled retention run (ADR-0015; INSP-RES-RETENTION)."""

from __future__ import annotations

import configparser
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import scheduled  # noqa: E402

STACK_ENV = """\
CAP_PG_DSN=postgresql://cap:pw@127.0.0.1:55432/cap
CAP_NATS_URL=nats://cap-monitor:x@127.0.0.1:54222  # read-only
CAP_S3_ENDPOINT=http://127.0.0.1:58333
CAP_S3_ACCESS_KEY=writer
CAP_S3_SECRET_KEY=writer-secret
"""


def policy() -> dict[str, object]:
    return json.loads((scheduled.ROOT / scheduled.POLICY).read_text(encoding="utf-8"))


def test_expiry_age_comes_from_the_committed_policy() -> None:
    assert scheduled.rc_d_days(policy()) == 7


@pytest.mark.parametrize("days", [0, -1, "7", True, None])
def test_invalid_or_missing_rc_d_limit_is_refused(days: object) -> None:
    bad = policy()
    for cls in bad["classes"]:  # type: ignore[union-attr]
        if cls.get("store", {}).get("bucket") == "cap-artifacts-rc-d":
            cls["limit"] = {"days": days}
    with pytest.raises(ValueError):
        scheduled.rc_d_days(bad)


def test_policy_without_rc_d_class_is_refused() -> None:
    with pytest.raises(ValueError):
        scheduled.rc_d_days({"classes": []})


def test_stack_env_is_parsed_without_trailing_comments() -> None:
    env = scheduled.parse_env(STACK_ENV + "\n# comment\n\n")
    assert env["CAP_NATS_URL"] == "nats://cap-monitor:x@127.0.0.1:54222"
    assert env["CAP_S3_ACCESS_KEY"] == "writer"


def test_child_env_uses_writer_identity_and_registry_dsn() -> None:
    env = scheduled.child_env(scheduled.parse_env(STACK_ENV), {"PATH": "/usr/bin"})
    assert env["CAP_S3_ACCESS_KEY"] == "writer"
    assert env["CAP_ARTIFACT_REGISTRY_DSN"] == "postgresql://cap:pw@127.0.0.1:55432/cap"
    assert env["PATH"] == "/usr/bin"


def test_explicit_registry_dsn_is_kept() -> None:
    env = scheduled.child_env(
        scheduled.parse_env(STACK_ENV),
        {"CAP_ARTIFACT_REGISTRY_DSN": "postgresql://other"},
    )
    assert env["CAP_ARTIFACT_REGISTRY_DSN"] == "postgresql://other"


@pytest.mark.parametrize(
    "missing", ["CAP_S3_SECRET_KEY", "CAP_PG_DSN", "CAP_S3_ENDPOINT"]
)
def test_missing_stack_value_is_unavailable(missing: str) -> None:
    text = "\n".join(
        line for line in STACK_ENV.splitlines() if not line.startswith(missing)
    )
    with pytest.raises(ValueError, match=missing):
        scheduled.child_env(scheduled.parse_env(text), {})


class Recorder:
    def __init__(self, statuses: Sequence[int]) -> None:
        self.statuses = list(statuses)
        self.commands: list[list[str]] = []

    def __call__(self, command: Sequence[str], env: Mapping[str, str]) -> int:
        self.commands.append(list(command))
        return self.statuses.pop(0)


def test_all_steps_run_in_order_with_the_policy_age() -> None:
    runner = Recorder([0, 0, 0])
    assert scheduled.run_all({}, 7, runner) == 0
    assert runner.commands[0][-4:] == ["cap_artifacts", "expire", "--days", "7"]
    assert runner.commands[1][-2:] == ["usage", "--otlp"]
    assert runner.commands[2][-1] == "headroom"


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [([1, 0, 0], 1), ([0, 0, 1], 1), ([2, 0, 0], 2), ([0, 1, 2], 2), ([0, -9, 0], 2)],
)
def test_failure_does_not_skip_later_steps_and_worst_status_wins(
    statuses: list[int], expected: int
) -> None:
    runner = Recorder(statuses)
    assert scheduled.run_all({}, 7, runner) == expected
    assert len(runner.commands) == 3


def test_output_never_contains_credentials(capsys: pytest.CaptureFixture[str]) -> None:
    env = scheduled.child_env(scheduled.parse_env(STACK_ENV), {})
    scheduled.run_all(env, 7, Recorder([0, 1, 0]))
    out = capsys.readouterr()
    assert "writer-secret" not in out.out + out.err
    assert "pw@" not in out.out + out.err


def test_units_run_the_scheduled_script_daily() -> None:
    service = configparser.ConfigParser(interpolation=None, strict=False)
    service.read(HERE.parent / "cap-retention.service")
    assert "tools/retention/scheduled.py" in service["Service"]["ExecStart"]
    assert service["Service"]["Type"] == "oneshot"
    timer = configparser.ConfigParser(interpolation=None)
    timer.read(HERE.parent / "cap-retention.timer")
    assert timer["Timer"]["OnCalendar"].startswith("*-*-*")
    assert timer["Timer"]["Persistent"] == "true"


def test_dry_run_is_passed_only_to_expiry() -> None:
    runner = Recorder([0, 0, 0])
    scheduled.run_all({}, 7, runner, dry_run=True)
    assert runner.commands[0][-1] == "--dry-run"
    assert all("--dry-run" not in c for c in runner.commands[1:])


def test_unknown_arguments_are_refused() -> None:
    assert scheduled.main(["--days", "1"]) == 2


def test_unreachable_registry_is_unavailable_without_the_dsn() -> None:
    import retention

    with pytest.raises(retention.Unavailable) as error:
        retention.registry_bytes("postgresql://cap:hunter22@127.0.0.1:1/cap")
    assert "hunter22" not in str(error.value)
