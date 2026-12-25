"""EnvironmentManifest: what an environment is supposed to run and what it runs (WP-PLAT-005).

An EnvironmentManifest (01 Item 43 §134-137) answers "what exactly is this
environment running?" in machine-readable form: EnvironmentID and class, the
execution target and its HardwareProfile, the runtime profile, the desired
release (bound by its ReleaseManifest fingerprint), the observed release (the
image reference every Compose service is actually configured with), DB schema,
contract, model, workflow and configuration versions, resource and external
dependency profiles, health and timestamps. It carries no secret plaintext.

The serialization is ADR-0016. ``content_sha256`` digests the canonical JSON of
every other field, the same rule the experiment runner applies.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any, cast

from cap_release.manifest import fingerprint, plaintext_secrets, schema_problems
from cap_release.registry import ImageRegistry

SCHEMA = "cap.environment-manifest/v1"
SCHEMA_FILE = "environment-manifest.schema.json"
FORMAL_CLASSES = frozenset({"EVALUATION", "DEMO"})


def content_sha256(document: Mapping[str, Any]) -> str:
    body = {key: value for key, value in document.items() if key != "content_sha256"}
    encoded = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def expected_services(
    registry: ImageRegistry, release: Mapping[str, Any]
) -> dict[str, str]:
    """Every Compose service the release pins, with its digest reference."""
    pinned = {
        str(item["name"]): str(item["reference"])
        for item in cast("list[dict[str, Any]]", release["service_images"])
    }
    return {
        service: pinned[image.name]
        for image in registry.images
        if image.name in pinned
        for service in image.compose_services
    }


def drift(expected: Mapping[str, str], observed: Mapping[str, str] | None) -> list[str]:
    if observed is None:
        return ["observed images could not be read"]
    problems = [
        f"{service}: runs {observed.get(service) or 'nothing'}, release pins {reference}"
        for service, reference in sorted(expected.items())
        if observed.get(service) != reference
    ]
    return problems


def build_environment_manifest(
    *,
    environment_id: str,
    environment_class: str,
    runtime_profile: str,
    host: str,
    hardware_profile_id: str | None,
    release: Mapping[str, Any],
    registry: ImageRegistry,
    observed: Mapping[str, str] | None,
    unhealthy: list[str] | None,
    generated_at: str,
    deployment_record_id: str | None = None,
    resource_profile_id: str | None = None,
    external_dependency_profile: str | None = None,
) -> dict[str, Any]:
    expected = expected_services(registry, release)
    problems = drift(expected, observed)
    if unhealthy is None:
        health: dict[str, Any] = {"status": "UNKNOWN", "unhealthy": []}
    else:
        health = {
            "status": "DEGRADED" if unhealthy else "HEALTHY",
            "unhealthy": sorted(unhealthy),
        }
    source = cast("dict[str, Any]", release["source"])
    document: dict[str, Any] = {
        "schema": SCHEMA,
        "environment_id": environment_id,
        "environment_class": environment_class,
        "runtime_profile": runtime_profile,
        "execution_target": {"host": host, "hardware_profile_id": hardware_profile_id},
        "desired_release": {
            "release_id": release["release_id"],
            "product_version": release["product_version"],
            "source_commit": source["commit"],
            "manifest_sha256": fingerprint(release),
        },
        "observed_release": {
            "services": dict(sorted((observed or {}).items())),
            "matches_desired": not problems,
            "drift": problems,
        },
        "config_revision": release["configuration_schema_version"],
        "db_schema_versions": release["database_schema_target"],
        "contract_versions": release["contract_catalog_version"],
        "model_versions": release["model_versions"],
        "workflow_versions": release["workflow_definition_versions"],
        "resource_profile_id": resource_profile_id,
        "external_dependency_profile": external_dependency_profile,
        "deployment_record_id": deployment_record_id,
        "health": health,
        "generated_at": generated_at,
    }
    document["content_sha256"] = content_sha256(document)
    found = validate_environment_manifest(document)
    if found:
        raise ValueError(f"the environment manifest would be invalid: {found}")
    return document


def validate_environment_manifest(
    document: Mapping[str, Any], release: Mapping[str, Any] | None = None
) -> list[str]:
    """Format problems; with ``release``, also every way it fails to run that release."""
    problems = schema_problems(SCHEMA_FILE, document)
    problems += [
        f"secret plaintext at {path}" for path in plaintext_secrets(dict(document))
    ]
    if problems:
        return problems
    if document["content_sha256"] != content_sha256(document):
        problems.append("content_sha256 does not match the manifest content")
    if release is not None:
        desired = cast("dict[str, Any]", document["desired_release"])
        observed = cast("dict[str, Any]", document["observed_release"])
        if desired["manifest_sha256"] != fingerprint(release):
            problems.append("desired release is not this ReleaseManifest")
        if desired["release_id"] != release.get("release_id"):
            problems.append("desired release_id differs from the ReleaseManifest")
        if not observed["matches_desired"] or observed["drift"]:
            problems.append(
                f"observed release drifts from desired: {observed['drift']}"
            )
    return problems
