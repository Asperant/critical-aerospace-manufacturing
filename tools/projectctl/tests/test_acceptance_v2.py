from pathlib import Path

from projectctl.acceptance_contract import evaluate_acceptance_v2, shadow_compare_v1_v2
from projectctl.scoped_fingerprint import compute_scoped_fingerprint


def _valid_v2(fp: str) -> dict:
    return {
        "schema": "cap.acceptance-evidence/v2",
        "wp_id": "WP-CORE-008",
        "canonical_owner": "Asrın Dündar",
        "requirement_bindings": ["FR-CORE-001"],
        "acceptance_criteria": ["DOD-WP-01"],
        "deliverable_bindings": ["services/core/main.py"],
        "source_provenance": {"commit": "a" * 40},
        "merge_identity": {"merge_commit": "b" * 40},
        "required_ci": [{"name": "ci-gate", "conclusion": "success"}],
        "integration_results": {"status": "PASS"},
        "dependency_acceptance": {"status": "PASS"},
        "evidence_digests": {"scoped_fingerprint": fp},
        "runtime_acceptance": {"status": "PASS"},
        "schema_version": "2",
        "policy_version": "1",
        "assessment_result": "PASS",
        "generation_provenance": {"trusted_workflow": True},
    }


def test_scoped_fingerprint_ignores_unrelated_docs(tmp_path: Path):
    src = tmp_path / "services/core/main.py"
    src.parent.mkdir(parents=True)
    src.write_text("print(1)\n")
    ci = tmp_path / "ci/required_checks.json"
    ci.parent.mkdir(parents=True)
    ci.write_text("{}")
    unrelated = tmp_path / "docs/unrelated.md"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("v1")

    fp1 = compute_scoped_fingerprint(
        tmp_path, wp_id="WP-CORE-008", relevant_paths=["services/core/main.py"]
    )
    unrelated.write_text("v2")
    fp2 = compute_scoped_fingerprint(
        tmp_path, wp_id="WP-CORE-008", relevant_paths=["services/core/main.py"]
    )
    assert fp1["valid"] and fp1["digest"] == fp2["digest"]

    src.write_text("print(2)\n")
    fp3 = compute_scoped_fingerprint(
        tmp_path, wp_id="WP-CORE-008", relevant_paths=["services/core/main.py"]
    )
    assert fp3["digest"] != fp1["digest"]


def test_v2_rejects_unsigned_agent_assertion_and_stale_fingerprint():
    rec = _valid_v2("fp1")
    ok = evaluate_acceptance_v2(
        rec,
        expected_wp="WP-CORE-008",
        expected_owner="Asrın Dündar",
        expected_fingerprint="fp1",
    )
    assert ok["result"] == "PASS"
    assert ok["transition_authorized"] is False

    rec_unsigned = _valid_v2("fp1")
    rec_unsigned["generation_provenance"] = {
        "trusted_workflow": False,
        "unsigned_agent_assertion": True,
    }
    bad = evaluate_acceptance_v2(
        rec_unsigned, expected_wp="WP-CORE-008", expected_owner="Asrın Dündar"
    )
    assert bad["result"] == "UNKNOWN"
    assert "UNSIGNED_AGENT_ASSERTION_REJECTED" in bad["missing_evidence"]


def test_shadow_comparison_blocks_missing_mandatory_acceptance():
    cmp_res = shadow_compare_v1_v2(
        {"result": "UNKNOWN", "missing_evidence": ["mandatory DoD missing"]},
        {"result": "PASS"},
    )
    assert cmp_res["migration_blocked"] is True
