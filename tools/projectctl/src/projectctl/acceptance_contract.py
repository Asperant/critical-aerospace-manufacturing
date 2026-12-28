"""Unified versioned acceptance evidence contract (CHG-110 / F-004).

Consumed by both projectctl check-done and Plane lifecycle reconciliation.
Separates technical assessment, evidence validity, lifecycle eligibility,
caller authorization, and actual Plane mutation.
"""

import json
from hashlib import sha256
from typing import Any

CONTRACT_SCHEMA_V2 = "cap.acceptance-evidence/v2"
REQUIRED_TOP_LEVEL = (
    "schema",
    "wp_id",
    "canonical_owner",
    "requirement_bindings",
    "acceptance_criteria",
    "deliverable_bindings",
    "source_provenance",
    "merge_identity",
    "required_ci",
    "integration_results",
    "dependency_acceptance",
    "evidence_digests",
    "runtime_acceptance",
    "schema_version",
    "policy_version",
    "assessment_result",
    "generation_provenance",
)


def evaluate_acceptance_v2(
    record: dict[str, Any],
    *,
    expected_wp: str,
    expected_owner: str,
    expected_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Fail-closed evaluation of a v2 acceptance record (never authorizes writes)."""
    errors: list[str] = []
    if record.get("schema") != CONTRACT_SCHEMA_V2:
        errors.append("UNSUPPORTED_ACCEPTANCE_SCHEMA")
    for field in REQUIRED_TOP_LEVEL:
        if field not in record:
            errors.append(f"MISSING_FIELD:{field}")
    if record.get("wp_id") != expected_wp:
        errors.append("WP_IDENTITY_MISMATCH")
    if record.get("canonical_owner") != expected_owner:
        errors.append("CANONICAL_OWNER_MISMATCH")

    prov = record.get("generation_provenance")
    if not isinstance(prov, dict) or prov.get("trusted_workflow") is not True:
        errors.append("UNTRUSTED_EVIDENCE_PROVENANCE")
    if prov and prov.get("unsigned_agent_assertion") is True:
        errors.append("UNSIGNED_AGENT_ASSERTION_REJECTED")

    ci = record.get("required_ci")
    if not isinstance(ci, list) or not ci:
        errors.append("REQUIRED_CI_MISSING")
    else:
        for item in ci:
            if not isinstance(item, dict) or item.get("conclusion") != "success":
                errors.append(
                    f"REQUIRED_CI_NOT_SUCCESS:{item.get('name') if isinstance(item, dict) else 'unknown'}"
                )

    if expected_fingerprint is not None:
        digests = record.get("evidence_digests") or {}
        if digests.get("scoped_fingerprint") != expected_fingerprint:
            errors.append("SCOPED_EVIDENCE_STALE")

    if record.get("revoked") is True or record.get("superseded") is True:
        errors.append("EVIDENCE_REVOKED_OR_SUPERSEDED")

    for gate in ("integration_results", "dependency_acceptance", "runtime_acceptance"):
        gval = record.get(gate)
        if not isinstance(gval, dict) or gval.get("status") not in {
            "PASS",
            "NOT_APPLICABLE",
        }:
            errors.append(f"GATE_NOT_PASS:{gate}")

    if record.get("assessment_result") != "PASS":
        errors.append("ACCEPTANCE_NOT_PASS")

    return {
        "schema_version": "projectctl-gate-v2",
        "wp_id": expected_wp,
        "result": "PASS" if not errors else "UNKNOWN",
        "transition_authorized": False,  # Never unconditional write authorization
        "missing_evidence": sorted(set(errors)),
        "digest": sha256(
            json.dumps(record, sort_keys=True).encode("utf-8")
        ).hexdigest(),
    }


NON_DELIVERABLE_TRACE_FILES = frozenset(
    {
        "docs/03_Requirements_Traceability_Matrix.md",
        "traceability/generated/requirements.csv",
        "traceability/trace_edges.yaml",
        "traceability/generated/evidence_coverage.csv",
    }
)


def is_unrelated_trace_drift_only(v1_payload: dict[str, Any]) -> bool:
    """Return True when v1 UNKNOWN stems solely from global traceability file hashes."""
    if v1_payload.get("result") == "PASS":
        return False
    missing = v1_payload.get("missing_evidence")
    if not isinstance(missing, list) or not missing:
        return False
    prefix = "EvidenceBundle artifact hash mismatch: "
    for item in missing:
        if not isinstance(item, str) or not item.startswith(prefix):
            return False
        rel = item[len(prefix) :].strip()
        if rel not in NON_DELIVERABLE_TRACE_FILES:
            return False
    return True


def shadow_compare_v1_v2(
    v1_result: dict[str, Any], v2_result: dict[str, Any]
) -> dict[str, Any]:
    """Compare legacy v1 and new v2 results in shadow mode before cutover."""
    v1_pass = v1_result.get("result") == "PASS"
    v2_pass = v2_result.get("result") == "PASS"
    discrepancy = None
    migration_blocked = False
    if not v1_pass and v2_pass:
        missing = " ".join(v1_result.get("missing_evidence", []))
        if (
            "mandatory" in missing.lower()
            or "missing" in missing.lower()
            or "dod" in missing.lower()
        ):
            discrepancy = "V2_PASS_WHERE_V1_MISSING_MANDATORY_ACCEPTANCE"
            migration_blocked = True
        else:
            discrepancy = "V1_DRIFT_RESOLVED_BY_V2"
    elif v1_pass and not v2_pass:
        discrepancy = "V2_STRICTER_THAN_V1"
    return {
        "v1_result": v1_result.get("result"),
        "v2_result": v2_result.get("result"),
        "discrepancy": discrepancy,
        "migration_blocked": migration_blocked,
    }
