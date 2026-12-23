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


def test_v2_comprehensive_evidence_gates(tmp_path: Path):
    src = tmp_path / "services/core/main.py"
    src.parent.mkdir(parents=True)
    src.write_text("print(1)\n")
    req = tmp_path / "02_requirements/FR-CORE-001.yaml"
    req.parent.mkdir(parents=True)
    req.write_text("id: FR-CORE-001\n")
    pol = tmp_path / "policy.json"
    pol.write_text('{"version": 1}')
    ci = tmp_path / "ci/required_checks.json"
    ci.parent.mkdir(parents=True)
    ci.write_text("{}")

    rel = [
        "services/core/main.py",
        "02_requirements/FR-CORE-001.yaml",
        "policy.json",
        "ci/required_checks.json",
    ]
    fp1 = compute_scoped_fingerprint(tmp_path, wp_id="WP-CORE-008", relevant_paths=rel)
    assert fp1["valid"]

    # Valid evidence passes
    ok = evaluate_acceptance_v2(
        _valid_v2(fp1["digest"]),
        expected_wp="WP-CORE-008",
        expected_owner="Asrın Dündar",
        expected_fingerprint=fp1["digest"],
    )
    assert ok["result"] == "PASS"

    # Unrelated main advancement does not change fingerprint
    unrelated = tmp_path / "docs/notes.md"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("unrelated\n")
    fp_unrel = compute_scoped_fingerprint(
        tmp_path, wp_id="WP-CORE-008", relevant_paths=rel
    )
    assert fp_unrel["digest"] == fp1["digest"]

    # Relevant source, requirement, or policy change invalidates fingerprint
    src.write_text("print(2)\n")
    fp_src = compute_scoped_fingerprint(
        tmp_path, wp_id="WP-CORE-008", relevant_paths=rel
    )
    assert fp_src["digest"] != fp1["digest"]
    assert (
        evaluate_acceptance_v2(
            _valid_v2(fp1["digest"]),
            expected_wp="WP-CORE-008",
            expected_owner="Asrın Dündar",
            expected_fingerprint=fp_src["digest"],
        )["result"]
        != "PASS"
    )

    req.write_text("id: FR-CORE-001\nupdated: true\n")
    fp_req = compute_scoped_fingerprint(
        tmp_path, wp_id="WP-CORE-008", relevant_paths=rel
    )
    pol.write_text('{"version": 2}')
    fp_pol = compute_scoped_fingerprint(
        tmp_path, wp_id="WP-CORE-008", relevant_paths=rel
    )
    assert (
        len({fp1["digest"], fp_src["digest"], fp_req["digest"], fp_pol["digest"]}) == 4
    )

    # Failed CI, skipped CI, failed external runtime/integration gate, missing evidence, replay wrong WP
    for bad_ci in (
        [{"name": "ci-gate", "conclusion": "failure"}],
        [{"name": "ci-gate", "conclusion": "skipped"}],
    ):
        ev = _valid_v2(fp1["digest"])
        ev["required_ci"] = bad_ci
        assert (
            evaluate_acceptance_v2(
                ev,
                expected_wp="WP-CORE-008",
                expected_owner="Asrın Dündar",
                expected_fingerprint=fp1["digest"],
            )["result"]
            != "PASS"
        )

    ev_ext = _valid_v2(fp1["digest"])
    ev_ext["runtime_acceptance"] = {"status": "FAIL"}
    bad_ext = evaluate_acceptance_v2(
        ev_ext,
        expected_wp="WP-CORE-008",
        expected_owner="Asrın Dündar",
        expected_fingerprint=fp1["digest"],
    )
    assert bad_ext["result"] != "PASS"

    ev_miss = _valid_v2(fp1["digest"])
    ev_miss.pop("merge_identity")
    assert (
        evaluate_acceptance_v2(
            ev_miss,
            expected_wp="WP-CORE-008",
            expected_owner="Asrın Dündar",
            expected_fingerprint=fp1["digest"],
        )["result"]
        != "PASS"
    )

    # Replay attempt against a different WP fails closed
    assert (
        evaluate_acceptance_v2(
            _valid_v2(fp1["digest"]),
            expected_wp="WP-CORE-009",
            expected_owner="Asrın Dündar",
            expected_fingerprint=fp1["digest"],
        )["result"]
        != "PASS"
    )

    # Shadow comparison: v1 PASS vs v2 FAIL
    shadow = shadow_compare_v1_v2({"result": "PASS", "missing_evidence": []}, bad_ext)
    assert shadow["discrepancy"] is not None

    from projectctl.acceptance_contract import is_unrelated_trace_drift_only

    assert is_unrelated_trace_drift_only(
        {
            "result": "UNKNOWN",
            "missing_evidence": [
                "EvidenceBundle artifact hash mismatch: docs/03_Requirements_Traceability_Matrix.md",
                "EvidenceBundle artifact hash mismatch: traceability/trace_edges.yaml",
            ],
        }
    )
    assert not is_unrelated_trace_drift_only(
        {
            "result": "UNKNOWN",
            "missing_evidence": [
                "EvidenceBundle artifact hash mismatch: services/manufacturing-core/src/http.py",
                "required DoD assessment is not PASS: DOD-WP-05",
            ],
        }
    )
