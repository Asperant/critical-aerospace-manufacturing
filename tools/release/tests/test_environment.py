"""WP-PLAT-005: EnvironmentManifest format, generation at deploy and drift detection."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from cap_release.deploy import deploy
from cap_release.environment import (
    build_environment_manifest,
    content_sha256,
    expected_services,
    validate_environment_manifest,
)
from cap_release.registry import load_registry
from test_deploy import DIGEST, OLD_DIGEST, FakeHost, make_manifest, previous


def environment(repo: Path, **changes: Any) -> dict[str, Any]:
    release = make_manifest(repo)
    registry = load_registry(repo)
    values: dict[str, Any] = {
        "environment_id": "evaluation",
        "environment_class": "EVALUATION",
        "runtime_profile": "full",
        "host": "ailab",
        "hardware_profile_id": "HP-AILAB-01",
        "release": release,
        "registry": registry,
        "observed": expected_services(registry, release),
        "unhealthy": [],
        "generated_at": "2026-12-26T10:00:00Z",
    }
    values.update(changes)
    return build_environment_manifest(**values)


def test_a_matching_environment_runs_exactly_its_release(repo: Path) -> None:
    release = make_manifest(repo)
    document = environment(repo, release=release)
    assert validate_environment_manifest(document, release) == []
    assert document["observed_release"]["matches_desired"] is True
    assert document["health"]["status"] == "HEALTHY"
    assert document["desired_release"]["source_commit"] == release["source"]["commit"]
    assert document["contract_versions"] == release["contract_catalog_version"]


def test_drift_is_named_per_service(repo: Path) -> None:
    release = make_manifest(repo)
    observed = expected_services(load_registry(repo), release)
    service = sorted(observed)[0]
    observed[service] = observed[service].replace(DIGEST, OLD_DIGEST)
    del observed[sorted(observed)[-1]]
    document = environment(repo, release=release, observed=observed)
    problems = validate_environment_manifest(document, release)
    assert document["observed_release"]["matches_desired"] is False
    assert len(document["observed_release"]["drift"]) == 2
    assert any("drifts from desired" in p for p in problems)


def test_unreadable_observation_is_drift_and_health_unknown(repo: Path) -> None:
    document = environment(repo, observed=None, unhealthy=None)
    assert document["observed_release"]["drift"] == [
        "observed images could not be read"
    ]
    assert document["health"]["status"] == "UNKNOWN"


def test_another_release_or_tampering_is_detected(repo: Path) -> None:
    document = environment(repo)
    other = make_manifest(repo, digest=OLD_DIGEST, commit="e" * 40, run=4)
    assert (
        "desired release is not this ReleaseManifest"
        in validate_environment_manifest(document, other)
    )
    tampered = copy.deepcopy(document)
    tampered["environment_class"] = "DEMO"
    assert "content_sha256 does not match the manifest content" in (
        validate_environment_manifest(tampered)
    )


def test_secret_plaintext_and_unknown_class_are_refused(repo: Path) -> None:
    with pytest.raises(ValueError):
        environment(repo, environment_class="PRODUCTION")
    document = environment(repo)
    leaked = dict(document, external_dependency_profile=None)
    leaked["execution_target"] = {
        "host": "ailab",
        "hardware_profile_id": None,
        "password": "x",
    }
    leaked["content_sha256"] = content_sha256(leaked)
    assert validate_environment_manifest(leaked)


def test_deploy_writes_the_environment_manifest_on_success(repo: Path) -> None:
    release = make_manifest(repo)
    host = FakeHost(observed=expected_services(load_registry(repo), release))
    outcome = deploy(
        release,
        load_registry(repo),
        host,
        environment_id="evaluation",
        environment_class="EVALUATION",
        hardware_profile_id="HP-AILAB-01",
        host_name="ailab",
    )
    assert outcome.record["result"] == "SUCCEEDED"
    (document,) = host.environments
    assert validate_environment_manifest(document, release) == []
    assert document["deployment_record_id"] == outcome.record["record_id"]
    assert document["execution_target"] == {
        "host": "ailab",
        "hardware_profile_id": "HP-AILAB-01",
    }


def test_after_rollback_the_environment_names_the_previous_release(repo: Path) -> None:
    host = FakeHost(smoke_ok=False)
    host.previous = previous(repo)
    old = host.previous[1]
    host.observed = expected_services(load_registry(repo), old)
    outcome = deploy(make_manifest(repo), load_registry(repo), host, host_name="ailab")
    assert outcome.record["result"] == "ROLLED_BACK"
    (document,) = host.environments
    assert validate_environment_manifest(document, old) == []


def test_a_failed_preflight_leaves_the_environment_manifest_alone(repo: Path) -> None:
    host = FakeHost(on_main=False)
    deploy(make_manifest(repo), load_registry(repo), host, host_name="ailab")
    assert host.environments == []
