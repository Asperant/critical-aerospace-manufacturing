"""WP-GOV-003: acceptance artefacts derived only from registry + sealed evidence.

INSP-GOV-ACCEPT (generation part), TEST-GOV-TRACELINT. Covers the evidence
applicability resolver (release, environment, level, boundary, HardwareProfile,
WorkloadProfile, metric), VERIFIED only from CURRENT applicable evidence, the
composite-score prohibition and reproducible, deterministic output.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from cap_trace.__main__ import main
from cap_trace.acceptance import (
    COVERAGE_FILE,
    RECORD_FILE,
    AcceptanceError,
    forbid_composite_score,
    generate,
)

ROOT = Path(__file__).resolve().parents[3]
RELEASE = "REL-0123456789ab-1"

REGISTRY: dict[str, Any] = {
    "schema": "cap.trace-registry/v1",
    "seeded_from": {
        "document": "docs/03_Requirements_Traceability_Matrix.md",
        "section": "17",
        "sha256": "0" * 64,
    },
    "requirements": {
        "FR-TST-001": {
            "meta": {"class": "F1", "owner": "Yavuz", "anchor": "a"},
            "acceptance": {
                "boundary_mode_final": "REAL",
                "evidence_target": "EV-L3",
                "env": "CI + INTEGRATION",
            },
            "state": {"coverage": "IMPLEMENTED", "planning": "P", "evidence": "E"},
        },
        "NFR-TST-001": {
            "meta": {"class": "H0", "owner": "Yavuz", "anchor": "b"},
            "acceptance": {
                "boundary_mode_final": "REAL",
                "evidence_target": "EV-L4",
                "env": "EVALUATION",
            },
            "state": {"coverage": "IMPLEMENTED", "planning": "P", "evidence": "E"},
            "measurement": {
                "metric": "rebuild duration",
                "threshold": "≤ 60 min",
                "workload": "benchmark-scale data",
                "hardware": "HP: accepted 16 GiB host",
                "observed": None,
            },
        },
        "NFR-TST-002": {
            "meta": {"class": "S2", "owner": "Yavuz", "anchor": "c"},
            "acceptance": {
                "boundary_mode_final": "REAL",
                "evidence_target": "EV-L3",
                "env": "INTEGRATION",
            },
            "state": {"coverage": "IMPLEMENTED", "planning": "P", "evidence": "E"},
            "measurement": {
                "metric": "lag",
                "threshold": "≤ 5 s",
                "workload": "N/A",
                "hardware": "N/A (not hardware-bound)",
            },
        },
    },
    "edges": [
        {
            "from": "FR-TST-001",
            "relation": "VERIFIED_BY",
            "to": "TEST-X",
            "applicability": "PLANNED",
        },
        {
            "from": "FR-TST-001",
            "relation": "VERIFIED_BY",
            "to": "RES-Y",
            "applicability": "PLANNED",
        },
        {
            "from": "FR-TST-001",
            "relation": "EVIDENCED_BY",
            "to": "EVID-TST-CI",
            "applicability": "RECORDED",
        },
        {
            "from": "FR-TST-001",
            "relation": "EVIDENCED_BY",
            "to": "EVID-TST-INT",
            "applicability": "RECORDED",
        },
        {
            "from": "NFR-TST-001",
            "relation": "VERIFIED_BY",
            "to": "BENCH-Z",
            "applicability": "PLANNED",
        },
        {
            "from": "NFR-TST-001",
            "relation": "EVIDENCED_BY",
            "to": "EVID-TST-BENCH",
            "applicability": "RECORDED",
        },
        {
            "from": "NFR-TST-002",
            "relation": "VERIFIED_BY",
            "to": "TEST-LAG",
            "applicability": "PLANNED",
        },
        {
            "from": "NFR-TST-002",
            "relation": "EVIDENCED_BY",
            "to": "EVID-TST-LAG",
            "applicability": "RECORDED",
        },
    ],
}


def binding(
    environment: str, level: str, results: dict[str, Any], **extra: Any
) -> dict[str, Any]:
    return {
        "release_id": RELEASE,
        "environment_class": environment,
        "environment_id": f"ENV-{environment}",
        "evidence_level": level,
        "boundary_mode": "REAL",
        "results": results,
        **extra,
    }


PASSING = {
    "EVID-TST-CI": binding(
        "CI", "EV-L3", {"FR-TST-001": {"verification": ["TEST-X"], "verdict": "PASS"}}
    ),
    "EVID-TST-INT": binding(
        "INTEGRATION",
        "EV-L3",
        {"FR-TST-001": {"verification": ["RES-Y", "TEST-X"], "verdict": "PASS"}},
    ),
    "EVID-TST-BENCH": binding(
        "EVALUATION",
        "EV-L4",
        {
            "NFR-TST-001": {
                "verification": ["BENCH-Z"],
                "verdict": "PASS",
                "measurement": {
                    "metric": "rebuild duration",
                    "observed": "41",
                    "unit": "min",
                },
            }
        },
        hardware_profile="HP-EVAL-16G",
        workload_profile="WL-BENCH-1",
    ),
    "EVID-TST-LAG": binding(
        "INTEGRATION",
        "EV-L3",
        {
            "NFR-TST-002": {
                "verification": ["TEST-LAG"],
                "verdict": "PASS",
                "measurement": {"metric": "lag", "observed": "1.2", "unit": "s"},
            }
        },
    ),
}


def build(
    tmp_path: Path,
    acceptance: Mapping[str, dict[str, Any] | None],
    registry: dict[str, Any] | None = None,
    release: str | None = RELEASE,
) -> tuple[dict[str, Any], dict[str, Any]]:
    registry_path = tmp_path / "trace_edges.yaml"
    registry_path.write_text(yaml.safe_dump(registry or REGISTRY), "utf-8")
    evidence = tmp_path / "evidence" / "WP-TST-001"
    for evidence_id, block in acceptance.items():
        folder = evidence / evidence_id
        folder.mkdir(parents=True, exist_ok=True)
        run = folder / "run.json"
        run.write_text(json.dumps({"run": evidence_id}), "utf-8")
        manifest: dict[str, Any] = {
            "schema": "cap.evidence-bundle/v1",
            "evidence_id": evidence_id,
            "work_package": "WP-TST-001",
            "artifacts": [
                {
                    "path": run.relative_to(tmp_path).as_posix(),
                    "sha256": hashlib.sha256(run.read_bytes()).hexdigest(),
                }
            ],
        }
        if block is not None:
            manifest["acceptance"] = block
        (folder / "manifest.json").write_text(json.dumps(manifest), "utf-8")
    manifest_path = None
    if release is not None:
        manifest_path = tmp_path / "release.json"
        manifest_path.write_text(
            json.dumps(
                {
                    "schema": "cap.release-manifest/v1",
                    "release_id": release,
                    "source": {"commit": "0123456789ab" + "0" * 28},
                }
            ),
            "utf-8",
        )
    files = generate(tmp_path, registry_path, tmp_path / "evidence", manifest_path)
    return json.loads(files[COVERAGE_FILE]), json.loads(files[RECORD_FILE])


def status(report: dict[str, Any], requirement: str) -> dict[str, Any]:
    return next(r for r in report["requirements"] if r["requirement_id"] == requirement)


def test_all_current_applicable_evidence_verifies_and_passes(tmp_path: Path) -> None:
    report, record = build(tmp_path, dict(PASSING))
    assert [
        status(report, r)["status"]
        for r in ("FR-TST-001", "NFR-TST-001", "NFR-TST-002")
    ] == [
        "VERIFIED",
        "VERIFIED",
        "VERIFIED",
    ]
    assert record["acceptance_status"] == "PRODUCT_PASS"
    assert (record["verified_f1_count"], record["active_f1_count"]) == (1, 1)
    assert record["h0_status"] == "PASS" and record["blocking_failures"] == []
    assert record["evidence_seal_ref"]["evidence_ids"] == sorted(PASSING)
    assert report["questions"]["evidence_by_release"] == {RELEASE: sorted(PASSING)}


def test_empty_evidence_is_a_complete_reproducible_product_fail(tmp_path: Path) -> None:
    report, record = build(tmp_path, {})
    assert {r["status"] for r in report["requirements"]} == {"UNVERIFIED"}
    assert record["acceptance_status"] == "PRODUCT_FAIL"
    assert record["blocking_failures"] == ["FR-TST-001", "NFR-TST-001"]
    assert sorted(report["questions"]["lacking_evidence"]) == sorted(
        REGISTRY["requirements"]
    )
    again, _ = build(tmp_path, {})
    assert again == report


def test_evidence_for_another_release_is_stale(tmp_path: Path) -> None:
    report, record = build(tmp_path, dict(PASSING), release="REL-ffffffffffff-9")
    assert status(report, "FR-TST-001")["status"] == "STALE"
    assert report["questions"]["stale_evidence"] == sorted(PASSING)
    assert record["acceptance_status"] == "PRODUCT_FAIL"


def test_without_a_target_release_nothing_is_current(tmp_path: Path) -> None:
    report, record = build(tmp_path, dict(PASSING), release=None)
    assert {r["status"] for r in report["requirements"]} == {"UNVERIFIED"}
    assert record["release_manifest_ref"] is None
    assert record["acceptance_status"] == "PRODUCT_FAIL"


def test_a_current_fail_fails_the_requirement_and_blocks(tmp_path: Path) -> None:
    evidence = copy.deepcopy(PASSING)
    evidence["EVID-TST-CI"]["results"]["FR-TST-001"]["verdict"] = "FAIL"
    report, record = build(tmp_path, evidence)
    assert status(report, "FR-TST-001")["status"] == "FAILED"
    assert report["questions"]["failed_f0_f1"] == ["FR-TST-001"]
    assert record["blocking_failures"] == ["FR-TST-001"]


def test_unknown_verdict_is_never_pass(tmp_path: Path) -> None:
    evidence = copy.deepcopy(PASSING)
    del evidence["EVID-TST-INT"]["results"]["FR-TST-001"]["verdict"]
    report, _ = build(tmp_path, evidence)
    row = status(report, "FR-TST-001")
    assert row["status"] == "UNVERIFIED"
    assert any(
        "UNKNOWN is never PASS" in r
        for e in row["evidence"]
        for r in e.get("reasons", [])
    )


def test_every_declared_method_and_environment_must_pass(tmp_path: Path) -> None:
    evidence = copy.deepcopy(PASSING)
    del evidence["EVID-TST-INT"]
    report, _ = build(tmp_path, evidence)
    row = status(report, "FR-TST-001")
    assert row["status"] == "UNVERIFIED"
    assert row["gaps"] == [
        "verification not passed: RES-Y",
        "environment not evidenced: INTEGRATION",
    ]


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"hardware_profile": None}, "HardwareProfile missing"),
        ({"workload_profile": None}, "WorkloadProfile missing"),
        ({"evidence_level": "EV-L3"}, "below target EV-L4"),
        ({"boundary_mode": "FIXTURE_ALLOWED"}, "REAL boundary required"),
        ({"environment_id": ""}, "environment_id missing"),
    ],
)
def test_binding_context_is_enforced(
    tmp_path: Path, change: dict[str, Any], reason: str
) -> None:
    evidence = copy.deepcopy(PASSING)
    evidence["EVID-TST-BENCH"].update(change)
    report, record = build(tmp_path, evidence)
    row = status(report, "NFR-TST-001")
    assert row["status"] == "UNVERIFIED"
    assert any(reason in r for r in row["evidence"][0]["reasons"])
    assert record["h0_status"] == "INCOMPLETE"


def test_nfr_measurement_must_name_the_registry_metric(tmp_path: Path) -> None:
    evidence = copy.deepcopy(PASSING)
    evidence["EVID-TST-BENCH"]["results"]["NFR-TST-001"]["measurement"]["metric"] = (
        "other"
    )
    report, _ = build(tmp_path, evidence)
    reasons = status(report, "NFR-TST-001")["evidence"][0]["reasons"]
    assert reasons == ["measured metric differs from the registry metric"]


def test_s2_failure_is_a_miss_but_not_a_product_blocker(tmp_path: Path) -> None:
    evidence = copy.deepcopy(PASSING)
    evidence["EVID-TST-LAG"]["results"]["NFR-TST-002"]["verdict"] = "FAIL"
    report, record = build(tmp_path, evidence)
    assert status(report, "NFR-TST-002")["status"] == "MISSED"
    assert record["s2_misses"] == ["NFR-TST-002"]
    assert record["acceptance_status"] == "PRODUCT_PASS"


def test_tampered_artifact_invalidates_the_bundle(tmp_path: Path) -> None:
    build(tmp_path, dict(PASSING))
    (tmp_path / "evidence/WP-TST-001/EVID-TST-CI/run.json").write_text("{}", "utf-8")
    files = generate(
        tmp_path,
        tmp_path / "trace_edges.yaml",
        tmp_path / "evidence",
        tmp_path / "release.json",
    )
    report = json.loads(files[COVERAGE_FILE])
    row = status(report, "FR-TST-001")
    assert row["status"] == "UNVERIFIED"
    assert row["evidence"][0]["state"] == "INVALID"


def test_registry_edge_without_a_bundle_result_is_unknown(tmp_path: Path) -> None:
    report, _ = build(tmp_path, {"EVID-TST-CI": None})
    rows = status(report, "FR-TST-001")["evidence"]
    assert [(r["evidence_id"], r["state"]) for r in rows] == [
        ("EVID-TST-CI", "UNKNOWN"),
        ("EVID-TST-INT", "UNKNOWN"),
    ]


@pytest.mark.parametrize(
    "value",
    [
        {"overall_score": 0.9},
        {"h0": {"weighted_mean": 1}},
        {"rows": [{"quality_index": 3}]},
        {"Average": 2},
    ],
)
def test_composite_quality_scores_are_refused(value: dict[str, Any]) -> None:
    with pytest.raises(AcceptanceError, match="NFR-GOV-010"):
        forbid_composite_score(value)


def test_generated_artefacts_carry_no_composite_score(tmp_path: Path) -> None:
    report, record = build(tmp_path, dict(PASSING))
    forbid_composite_score(report)
    forbid_composite_score(record)


def test_repository_registry_dry_run_against_empty_evidence(tmp_path: Path) -> None:
    """The real 306-requirement registry flows through the whole pipeline."""
    files = generate(ROOT, ROOT / "traceability/trace_edges.yaml", tmp_path, None)
    report = json.loads(files[COVERAGE_FILE])
    record = json.loads(files[RECORD_FILE])
    registry = yaml.safe_load(
        (ROOT / "traceability/trace_edges.yaml").read_text("utf-8")
    )
    assert len(report["requirements"]) == len(registry["requirements"])
    assert "VERIFIED" not in {r["status"] for r in report["requirements"]}
    assert record["acceptance_status"] == "PRODUCT_FAIL"
    assert record["active_f0_count"] + record["active_f1_count"] > 0
    assert files == generate(
        ROOT, ROOT / "traceability/trace_edges.yaml", tmp_path, None
    )


def test_cli_check_and_require_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(ROOT)
    out = tmp_path / "out"
    empty = tmp_path / "none"
    empty.mkdir()
    args = ["acceptance", "--out", str(out), "--evidence-root", str(empty)]
    assert main(args) == 0
    assert main([*args, "--check"]) == 0
    (out / RECORD_FILE).write_text("{}", "utf-8")
    assert main([*args, "--check"]) == 1
    assert main([*args, "--require-pass"]) == 1
