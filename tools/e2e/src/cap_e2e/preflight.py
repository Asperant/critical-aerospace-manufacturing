"""What must be true before E2E-01 can run, and who has to supply what is missing.

Preflight observes; it never sets canonical dependency readiness. A configured
producer binding is not proof that the producer works: only a real probe can PASS a
producer. Probes exist only for boundaries with a published read contract owned by
this work package (see ``cap_e2e.probes``); every other producer reports UNAVAILABLE.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from cap_release.manifest import (
    contract_catalog_version,
    fingerprint,
    validate_manifest,
)
from cap_release.record import validate_record

from cap_e2e.common import (
    HarnessError,
    Status,
    own_schema,
    read_json,
    schema_errors,
)
from cap_e2e.probes import NO_PROBE, Probe, build_probes
from cap_e2e.producers import PRODUCERS, Producer
from cap_e2e.scenario import CheckpointSpec, Scenario


@dataclass(frozen=True)
class Finding:
    check: str
    status: Status
    detail: str
    node: str | None = None
    work_packages: str | None = None
    owner: str | None = None
    artifact: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "status": self.status.value}


REAL_PROBES: Mapping[str, Probe] = build_probes(Path(__file__).resolve().parents[4])
"""Real boundary probes by capability. Adding one is a reviewed change. They check
contracts of this source tree; ``run_preflight`` rebinds them to its ``checkout``."""


def load_bindings(path: Path) -> dict[str, Any]:
    bindings = read_json(path)
    errors = schema_errors(own_schema("bindings.schema.json"), bindings)
    if errors:
        raise HarnessError(f"bindings: {'; '.join(errors)}")
    unknown = set(bindings["producers"]) - {item.capability for item in PRODUCERS}
    if unknown:
        raise HarnessError("bindings name an unknown capability")
    return bindings


def _git(checkout: Path, *args: str) -> tuple[int, str]:
    done = subprocess.run(
        ["git", "-C", str(checkout), *args],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return done.returncode, done.stdout.strip()


def checkout_identity(checkout: Path) -> tuple[str | None, bool | None]:
    """``(HEAD, tree is clean)``; unreadable facts stay ``None``."""
    code, head = _git(checkout, "rev-parse", "HEAD")
    status_code, status = _git(
        checkout, "status", "--porcelain", "--untracked-files=all"
    )
    return (
        head if code == 0 else None,
        (not status) if status_code == 0 else None,
    )


def _release(
    bindings: Mapping[str, Any], checkout: Path, main_ref: str
) -> tuple[list[Finding], dict[str, Any] | None]:
    path = bindings["release_manifest"]
    if path is None:
        return [
            Finding(
                "release.manifest",
                Status.UNAVAILABLE,
                "no ReleaseManifest of an immutable main-derived release is bound",
                owner="Yavuz",
                artifact="cap.release-manifest/v1",
            )
        ], None
    manifest = read_json(Path(path))
    problems = validate_manifest(manifest)
    if problems:
        return [Finding("release.manifest", Status.FAIL, "; ".join(problems[:5]))], None
    findings = [Finding("release.manifest", Status.PASS, manifest["release_id"])]
    commit = manifest["source"]["commit"]
    on_main = manifest["source"]["ref"] == "refs/heads/main"
    code, _ = _git(checkout, "merge-base", "--is-ancestor", commit, main_ref)
    findings.append(
        Finding(
            "release.main_derived",
            Status.PASS if on_main and code == 0 else Status.FAIL,
            "release source must be refs/heads/main and an ancestor of main",
        )
    )
    head, clean = checkout_identity(checkout)
    findings.append(
        Finding(
            "release.no_manual_patch",
            Status.PASS if head == commit and clean else Status.FAIL,
            "the checkout must be the release commit with a clean tree",
        )
    )
    same = (
        contract_catalog_version(checkout)["digest"]
        == manifest["contract_catalog_version"]["digest"]
    )
    findings.append(
        Finding(
            "release.contracts",
            Status.PASS if same else Status.FAIL,
            "the contract catalog must equal the release's catalog digest",
        )
    )
    workflow = manifest["workflow_definition_versions"]["state"]
    findings.append(
        Finding(
            "release.workflow_definition",
            Status.PASS if workflow == "BOUND" else Status.UNAVAILABLE,
            "E2E-01 needs a released Automation workflow definition",
            node="DN-AUTO-DURABLE",
            work_packages="WP-AUTO-001 WP-AUTO-002",
            owner="Batu",
        )
    )
    return findings, manifest


def _deployment(
    bindings: Mapping[str, Any], manifest: Mapping[str, Any] | None
) -> Finding:
    path = bindings["deployment_record"]
    if path is None or manifest is None:
        return Finding(
            "release.deployment",
            Status.UNAVAILABLE,
            "no INTEGRATION DeploymentRecord of the bound release",
            owner="Yavuz",
            artifact="cap.deployment-record/v1",
        )
    record = read_json(Path(path))
    problems = validate_record(record, manifest)
    if not problems:
        host = record["host_source"]
        commit = manifest["source"]["commit"]
        expected = {
            "release_id": record["release_id"] == manifest["release_id"],
            "manifest_sha256": record["manifest_sha256"] == fingerprint(manifest),
            "environment": record["environment"]
            == {"id": "INTEGRATION", "class": "INTEGRATION"},
            "result": record["result"] == "SUCCEEDED",
            "host_source": host["checked_out_commit"] == commit
            and host["manual_patches"] == 0,
            "main_derived": record["supply_chain_verification"]["main_derived"],
        }
        problems = [name for name, ok in expected.items() if not ok]
    if problems:
        return Finding("release.deployment", Status.FAIL, "; ".join(problems[:6]))
    return Finding("release.deployment", Status.PASS, str(record["record_id"]))


def _producer(
    producer: Producer, bindings: Mapping[str, Any], probes: Mapping[str, Probe]
) -> Finding:
    binding = bindings["producers"].get(producer.capability)
    probe = probes.get(producer.capability)
    if binding is None:
        status, detail = Status.UNAVAILABLE, "no producer binding is configured"
    elif probe is None:
        reason = NO_PROBE.get(producer.capability)
        status, detail = (
            Status.UNAVAILABLE,
            "configured, but no real probe of this boundary exists yet"
            + (f": {reason}" if reason else ""),
        )
    else:
        status, detail = probe(producer, binding)
    return Finding(
        f"producer.{producer.capability}",
        status,
        detail,
        node=producer.node,
        work_packages=producer.work_packages,
        owner=producer.owner,
        artifact=producer.contract or "no published contract for this boundary",
    )


def _registered_contracts(checkout: Path) -> set[str]:
    found: set[str] = set()
    for path in (checkout / "packages" / "contracts" / "registry").glob("*.json"):
        try:
            found.add(json.loads(path.read_text("utf-8"))["contract_id"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def _checkpoint_findings(spec: CheckpointSpec | None, checkout: Path) -> list[Finding]:
    """The E2ECheckpointSpec must exist, be consistent and be frozen (Item 67 s206)."""
    owner = {"node": "CK-E2E01", "work_packages": "WP-TEST-006", "owner": "Batu"}
    if spec is None:
        return [
            Finding(
                "checkpoint.spec",
                Status.UNAVAILABLE,
                "no E2ECheckpointSpec is loaded",
                **owner,
            )
        ]
    document = spec.document
    unknown_services = sorted(
        set(document["required_services"]) - {item.capability for item in PRODUCERS}
    )
    unknown_contracts = sorted(
        set(document["required_contracts"]) - _registered_contracts(checkout)
    )
    declared_contracts = {
        producer.contract for producer in PRODUCERS if producer.contract is not None
    }
    omitted_contracts = sorted(declared_contracts - set(document["required_contracts"]))
    consistent = not (unknown_services or unknown_contracts or omitted_contracts)
    details = [
        *unknown_services,
        *unknown_contracts,
        *(f"producer contract omitted: {contract}" for contract in omitted_contracts),
    ]
    return [
        Finding(
            "checkpoint.consistency",
            Status.PASS if consistent else Status.FAIL,
            "all named services and producer contracts are registered"
            if consistent
            else "the spec names an unknown service/contract or omits a producer "
            "contract: " + ", ".join(details),
            **owner,
        ),
        Finding(
            "checkpoint.frozen",
            Status.PASS
            if document["freeze_status"] == "FROZEN"
            else Status.UNAVAILABLE,
            "the E2ECheckpointSpec must be versioned and frozen before formal "
            "execution (Item 67 section 206); the pre-formal review (section 218) "
            "has not frozen it",
            **owner,
        ),
    ]


def run_preflight(
    scenario: Scenario,
    bindings: Mapping[str, Any],
    checkout: Path,
    *,
    main_ref: str = "origin/main",
    probes: Mapping[str, Probe] | None = None,
    spec: CheckpointSpec | None = None,
) -> tuple[list[Finding], dict[str, Any] | None]:
    """Every finding, plus the release manifest when one is bound and valid.

    Without ``probes`` the real ones run, validating against ``checkout``'s contracts.
    """
    if probes is None:
        probes = build_probes(checkout)
    document = scenario.document
    findings = [
        *_checkpoint_findings(spec, checkout),
        Finding(
            "scenario.frozen",
            Status.PASS
            if document["freeze_status"] == "FROZEN"
            else Status.UNAVAILABLE,
            "a formal run needs a frozen ScenarioVersion",
            node="CK-E2E01",
            work_packages="WP-TEST-006",
            owner="Batu",
        ),
        Finding(
            "scenario.inspection_generator",
            Status.PASS
            if document["inspection"]["generator_version"]
            else Status.UNAVAILABLE,
            "no versioned synthetic inspection artifact generator is bound",
            node="DN-VIS-ARTCON",
            work_packages="Simulator and Vision artifact path",
            owner="Batu and Selman",
        ),
        Finding(
            "environment.id",
            Status.PASS
            if bindings["environment_id"] == document["environment_id"]
            else Status.FAIL,
            "formal EnvironmentID is INTEGRATION",
        ),
    ]
    findings.append(
        Finding(
            "milestone.m2_contract_readiness",
            Status.UNAVAILABLE,
            "no recorded result of the end-S4 contract readiness table (DEP-177)",
            node="MS-M2",
            owner="all capability owners",
        )
    )
    bound = bindings["environment_manifest"] is not None
    findings.append(
        Finding(
            "environment.manifest",
            Status.UNAVAILABLE,
            "no published EnvironmentManifest schema to validate the bound file"
            if bound
            else "no EnvironmentManifest is bound",
            owner="Yavuz",
        )
    )
    findings.append(
        Finding(
            "environment.clean_reset",
            Status.UNAVAILABLE,
            "a clean reset with known schema, scenario, seed and evidence state is "
            "not demonstrated: the compose `e2e` profile is a description (infra, "
            "Temporal, Qdrant, MLflow and the demo adapters), not evidence of the "
            "application topology or of a reset",
            owner="Yavuz",
        )
    )
    release, manifest = _release(bindings, checkout, main_ref)
    findings += release
    findings.append(_deployment(bindings, manifest))
    findings += [_producer(item, bindings, probes) for item in PRODUCERS]
    missing = [
        role
        for role, ref in bindings["oracle_denied_credential_refs"].items()
        if ref is None
    ]
    findings.append(
        Finding(
            "oracle.credential_roles",
            Status.UNAVAILABLE if missing else Status.PASS,
            "runtime credential names for the Oracle denial test",
            node="DN-SIM-ORACLE",
            work_packages="WP-SIM-005",
            owner="Batu",
        )
    )
    return findings, manifest


def overall(findings: list[Finding]) -> Status:
    statuses = {item.status for item in findings}
    if Status.FAIL in statuses:
        return Status.FAIL
    return Status.PASS if statuses == {Status.PASS} else Status.UNAVAILABLE
