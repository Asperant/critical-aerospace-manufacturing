"""TEST-CICD-005-001: operator rollback to a known-good release (NFR-REC-005).

The rollback-safe migration policy, the choice of the known-good target, and the
rollback itself decided against a fake host: a refused preflight rolls nothing out,
the schema is never reverted, and the record states the duration and the verdict.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from cap_release.environment import expected_services, validate_environment_manifest
from cap_release.manifest import fingerprint
from cap_release.migrations import Entry
from cap_release.record import validate_record
from cap_release.registry import load_registry
from cap_release.rollback import (
    RollbackError,
    choose_target,
    compatible_versions,
    current_release,
    known_good,
    migration_compatibility,
    rollback,
)
from test_deploy import OLD_DIGEST, FakeHost, make_manifest, results

OLD_COMMIT = "b" * 40
NEW_COMMIT = "c" * 40


def entries(*versions: str) -> list[Entry]:
    return [Entry(v, f"sha-{v}") for v in versions]


# --- the migration policy ---------------------------------------------------------


def test_same_schema_is_compatible() -> None:
    verdict, _ = migration_compatibility(entries("1", "2"), entries("1", "2"), set())
    assert verdict == "SAME_SCHEMA"


def test_newer_declared_expand_only_migrations_are_compatible() -> None:
    verdict, detail = migration_compatibility(
        entries("1"), entries("1", "2", "3"), {"2", "3"}
    )
    assert verdict == "EXPAND_ONLY" and "2, 3" in detail


@pytest.mark.parametrize(
    ("ledger", "declared", "why"),
    [
        (entries("1", "2"), set[str](), "not declared"),  # undeclared = incompatible
        (entries("1", "2", "3"), {"2"}, "3"),
        (entries("1"), set[str](), "behind"),
        ([Entry("1", "other")], set[str](), "position 1"),
        (None, set[str](), "restore"),
        ([], set[str](), "restore"),
    ],
)
def test_incompatible_ledgers_are_unsafe(
    ledger: list[Entry] | None, declared: set[str], why: str
) -> None:
    verdict, detail = migration_compatibility(
        entries("1") if why != "behind" else entries("1", "2"), ledger, declared
    )
    assert verdict == "UNSAFE" and why in detail


def test_declarations_are_read_and_malformed_ones_refused() -> None:
    text = json.dumps(
        {
            "schema": "cap.migration-compatibility/v1",
            "migrations": {
                "core": {
                    "0008_a": {
                        "previous_release_compatible": True,
                        "reason": "add column",
                    },
                    "0009_b": {"previous_release_compatible": False, "reason": "drop"},
                }
            },
        }
    )
    assert compatible_versions(text) == {"core": {"0008_a"}}
    assert compatible_versions(None) == {}
    for bad in (
        "{}",
        json.dumps({"schema": "cap.migration-compatibility/v1", "migrations": []}),
        json.dumps(
            {
                "schema": "cap.migration-compatibility/v1",
                "migrations": {"core": {"x": {"previous_release_compatible": True}}},
            }
        ),
    ):
        with pytest.raises(ValueError):
            compatible_versions(bad)


def test_the_repository_declarations_file_is_valid(repo: Path) -> None:
    declared = compatible_versions(
        (repo / "release/migration_compatibility.json").read_text("utf-8")
    )
    components = {m.component for m in load_registry(repo).migrations}
    assert set(declared) == components


# --- which release is current and which is known-good ---------------------------------


def record(release: str, result: str, **extra: Any) -> dict[str, Any]:
    rolled = result != "FAILED" or extra.pop("rolled_out", False)
    stages = [
        {"stage": "preflight", "result": "PASSED"},
        {"stage": "rollout", "result": "PASSED" if rolled else "NOT_RUN"},
    ]
    return {"release_id": release, "result": result, "stages": stages, **extra}


def test_current_and_known_good_follow_the_history() -> None:
    history = [
        record("A", "SUCCEEDED"),
        record("B", "SUCCEEDED"),
        record("C", "FAILED"),  # preflight refused; nothing rolled out
    ]
    assert current_release(history) == "B"
    assert known_good(history) == ["B", "A"]
    assert choose_target(history, "B", None) == "A"


def test_a_rolled_back_release_is_not_known_good_until_it_succeeds_again() -> None:
    history = [
        record("A", "SUCCEEDED"),
        record("B", "SUCCEEDED"),
        record("A", "SUCCEEDED", operation="ROLLBACK", rollback_of_release_id="B"),
    ]
    assert current_release(history) == "A"
    assert known_good(history) == ["A"]
    with pytest.raises(RollbackError):
        choose_target(history, "A", None)
    history.append(record("B", "SUCCEEDED"))
    assert known_good(history) == ["B", "A"]


def test_the_deploy_own_rollback_moves_current_and_rejects_the_release() -> None:
    history = [
        record("A", "SUCCEEDED"),
        record(
            "B", "ROLLED_BACK", rollback={"to_release_id": "A", "result": "SUCCEEDED"}
        ),
    ]
    assert current_release(history) == "A"
    assert known_good(history) == ["A"]


def test_a_requested_target_must_be_known_good_and_not_current() -> None:
    history = [record("A", "SUCCEEDED"), record("B", "SUCCEEDED")]
    assert choose_target(history, "B", "A") == "A"
    for requested in ("B", "Z"):
        with pytest.raises(RollbackError):
            choose_target(history, "B", requested)


# --- the rollback against a fake host -------------------------------------------------


class RollbackFake(FakeHost):
    def __init__(self, repo: Path, **overrides: Any) -> None:
        self.old = make_manifest(repo, digest=OLD_DIGEST, commit=OLD_COMMIT, run=4)
        self.new = make_manifest(repo, commit=NEW_COMMIT, run=5)
        self.records = [
            {
                **record(self.old["release_id"], "SUCCEEDED"),
                "manifest_sha256": fingerprint(self.old),
            },
            {
                **record(self.new["release_id"], "SUCCEEDED"),
                "manifest_sha256": fingerprint(self.new),
            },
        ]
        self.compatibility: tuple[str, str] = (
            "SAME_SCHEMA",
            "the database is at the target schema",
        )
        super().__init__(**{"commit": OLD_COMMIT, **overrides})

    def history(self) -> list[dict[str, Any]]:
        return self.records

    def stored_release(self, release_id: str) -> dict[str, Any] | None:
        return {self.old["release_id"]: self.old, self.new["release_id"]: self.new}.get(
            release_id
        )

    def schema_compatibility(self, target: Any, replaced: Any) -> tuple[str, str]:
        assert replaced is self.new
        return self.compatibility


def test_a_compatible_rollback_runs_without_migrating_and_records_its_duration(
    repo: Path,
) -> None:
    host = RollbackFake(repo)
    outcome = rollback(load_registry(repo), host)
    rec = outcome.record
    assert outcome.exit_code == 0 and rec["result"] == "SUCCEEDED"
    assert (
        rec["operation"] == "ROLLBACK" and rec["release_id"] == host.old["release_id"]
    )
    assert rec["rollback_of_release_id"] == host.new["release_id"]
    assert results(rec) == {
        "preflight": "PASSED",
        "migrate": "SKIPPED",
        "rollout": "PASSED",
        "health": "PASSED",
        "smoke": "PASSED",
    }
    assert host.migrations == [] and len(host.rollouts) == 1
    assert OLD_DIGEST in host.rollouts[0]
    assert rec["duration_seconds"] > 0
    assert rec["migration_compatibility"]["verdict"] == "SAME_SCHEMA"
    assert validate_record(rec, host.old) == [] and host.saved[-1][1] == rec


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (
            {"compatibility": ("UNSAFE", "newer migration(s) 0009 are not declared")},
            "UNSAFE",
        ),
        ({"compatibility": ("UNKNOWN", "the database could not be read")}, "UNKNOWN"),
        ({"commit": NEW_COMMIT}, "git checkout --detach " + OLD_COMMIT),
        ({"changes": [" M compose.yaml"]}, "manual change"),
        ({"on_main": False}, "not on main"),
        ({"gate": "failure"}, "ci-gate"),
        ({"digests_present": False}, "digest not found"),
    ],
)
def test_a_refused_preflight_rolls_nothing_back(
    repo: Path, change: dict[str, Any], reason: str
) -> None:
    host = RollbackFake(repo, **change)
    outcome = rollback(load_registry(repo), host)
    assert outcome.exit_code == 1 and outcome.record["result"] == "FAILED"
    assert reason in outcome.record["stages"][0]["detail"]
    assert host.rollouts == [] and host.migrations == []
    assert validate_record(outcome.record, host.old) == []


def test_a_failed_smoke_after_rollback_is_failed_not_retried(repo: Path) -> None:
    host = RollbackFake(repo, smoke_ok=False)
    outcome = rollback(load_registry(repo), host)
    assert outcome.record["result"] == "FAILED" and len(host.rollouts) == 1
    assert results(outcome.record)["smoke"] == "FAILED"


def test_a_succeeded_rollback_rewrites_the_environment_manifest(repo: Path) -> None:
    # WP-PLAT-005 binding: after the rollback the environment names the target release.
    host = RollbackFake(repo)
    host.observed = expected_services(load_registry(repo), host.old)
    outcome = rollback(
        load_registry(repo),
        host,
        environment_id="evaluation",
        environment_class="EVALUATION",
        hardware_profile_id="HP-AILAB-01",
        host_name="ailab",
    )
    assert outcome.record["result"] == "SUCCEEDED"
    (document,) = host.environments
    assert validate_environment_manifest(document, host.old) == []
    assert validate_environment_manifest(document, host.new) != []
    assert document["deployment_record_id"] == outcome.record["record_id"]
    assert document["environment_class"] == "EVALUATION"
    assert document["execution_target"] == {
        "host": "ailab",
        "hardware_profile_id": "HP-AILAB-01",
    }


def test_a_rollback_still_running_the_replaced_digests_is_drift(repo: Path) -> None:
    host = RollbackFake(repo)
    host.observed = expected_services(load_registry(repo), host.new)
    rollback(load_registry(repo), host, host_name="ailab")
    (document,) = host.environments
    assert document["observed_release"]["matches_desired"] is False
    assert validate_environment_manifest(document, host.old) != []


@pytest.mark.parametrize("change", [{"smoke_ok": False}, {"gate": "failure"}])
def test_a_failed_rollback_or_plan_leaves_the_environment_manifest_alone(
    repo: Path, change: dict[str, Any]
) -> None:
    host = RollbackFake(repo, **change)
    rollback(load_registry(repo), host, host_name="ailab")
    plan = RollbackFake(repo)
    rollback(load_registry(repo), plan, plan_only=True)
    assert host.environments == [] and plan.environments == []


def test_the_plan_checks_everything_and_changes_nothing(repo: Path) -> None:
    host = RollbackFake(repo)
    plan = rollback(load_registry(repo), host, plan_only=True)
    assert plan.exit_code == 0 and plan.record["would_roll_back"] is True
    assert plan.record["to_release_id"] == host.old["release_id"]
    assert host.rollouts == [] and host.saved == []
    host.compatibility = ("UNSAFE", "behind")
    assert rollback(load_registry(repo), host, plan_only=True).exit_code == 1


def test_a_tampered_stored_manifest_is_refused(repo: Path) -> None:
    host = RollbackFake(repo)
    host.records[0]["manifest_sha256"] = "0" * 64
    with pytest.raises(RollbackError):
        rollback(load_registry(repo), host)
    assert host.rollouts == []


def test_nothing_deployed_means_nothing_to_roll_back(repo: Path) -> None:
    host = RollbackFake(repo)
    host.records = []
    with pytest.raises(RollbackError):
        rollback(load_registry(repo), host)


def test_a_rollback_record_must_tell_the_truth(repo: Path) -> None:
    host = RollbackFake(repo)
    rec = rollback(load_registry(repo), host).record
    for mutate, problem in (
        ({"rollback_of_release_id": rec["release_id"]}, "other than"),
        (
            {"migration_compatibility": {"verdict": "UNSAFE", "detail": "x"}},
            "compatible schema",
        ),
        (
            {"rollback": {"to_release_id": "x", "result": "SUCCEEDED"}},
            "does not itself",
        ),
    ):
        assert any(problem in p for p in validate_record({**rec, **mutate}, host.old))
    migrated = json.loads(json.dumps(rec))
    migrated["stages"][1]["result"] = "PASSED"
    assert any("migrate SKIPPED" in p for p in validate_record(migrated, host.old))


def test_confine_puts_every_composition_service_in_the_envelope(repo: Path) -> None:
    import yaml
    from cap_release.deploy import confine, render_override

    class Loader(yaml.SafeLoader):
        pass

    Loader.add_multi_constructor("!", lambda loader, suffix, node: None)
    released = render_override(load_registry(repo), make_manifest(repo))
    services = ["postgres", "demo-core", "mlflow", "keycloak"]
    text = confine(released, services, "cap-eval-16g.slice")
    body = yaml.load(text, Loader=Loader)["services"]  # noqa: S506 - test-only loader
    for name in services:
        assert body[name]["cgroup_parent"] == "cap-eval-16g.slice"
    assert body["demo-core"]["image"].endswith("@sha256:" + "a" * 64)
    released_names = set(yaml.load(released, Loader=Loader)["services"])  # noqa: S506
    assert set(body) == released_names | set(services)
    assert all(v["cgroup_parent"] == "cap-eval-16g.slice" for v in body.values())
