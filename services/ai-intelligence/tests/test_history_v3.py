from __future__ import annotations

import copy
import hashlib
import json
import runpy
import sys
from pathlib import Path

import pytest
from ai_intelligence.predictive.history_v3 import (
    HistoryV3Error,
    HistoryV3Export,
    build_m2_dataset_from_history_v3,
    history_v3_validation_summary,
    load_history_v3_export,
    m2_binding_gaps,
    m2_lineage_groups_for_history_v3_exports,
    m2_split_manifest_id_for_export,
    m3_binding_gaps,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = (
    ROOT
    / "services/manufacturing-simulator/contracts/v3/operational-history-export.contract-test.json"
)


def _canonical(document: object) -> bytes:
    return json.dumps(
        document, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _record(run: dict[str, object], index: int = 0) -> dict[str, object]:
    simulation_time = run["simulation_time"]
    assert isinstance(simulation_time, dict)
    unit = simulation_time["unit"]
    return {
        "provenance_class": "SYNTHETIC",
        "scenario_id": run["scenario_id"],
        "scenario_version": run["scenario_version"],
        "seed_set_id": run["seed_set_id"],
        "seed_set_version": run["seed_set_version"],
        "seed": run["seed"],
        "simulator_version": run["simulator_version"],
        "simulation_time_unit": unit,
        "world_id": run["world_id"],
        "simulation_run_id": run["simulation_run_id"],
        "scenario_revision_sha256": run["scenario_revision_sha256"],
        "event_index": index,
        "simulation_time": {"tick": index, "unit": unit},
        "canonical_references": {
            "binding_status": "UNBOUND",
            "core_snapshot_digest": None,
            "product_family": None,
            "lot": None,
            "route": None,
            "operation": None,
            "resource": None,
            "serialized_component": None,
        },
        "event": {"kind": "PROCESS_COMPLETED", "attributes": {}},
        "branch_id": run["branch_id"],
        "core_snapshot_digest": None,
    }


def _write_export(tmp_path: Path, records: list[dict[str, object]]) -> Path:
    bundle = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = bundle["runs"][0]
    assert isinstance(run, dict)
    lines = [_canonical(record) + b"\n" for record in records]
    event_bytes = b"".join(lines)
    run["event_count"] = len(records)
    run["event_history_sha256"] = hashlib.sha256(event_bytes).hexdigest()
    run["canonical_binding_status"] = "UNBOUND"
    bundle["event_history_sha256"] = hashlib.sha256(event_bytes).hexdigest()
    bundle["records"] = records
    (tmp_path / "events.jsonl").write_bytes(event_bytes)
    manifest = {key: value for key, value in bundle.items() if key != "records"}
    (tmp_path / "manifest.json").write_bytes(_canonical(manifest) + b"\n")
    return tmp_path


def _bound_lineage_export(
    run_id: str, lot_id: str, component_id: str, *, revision: str = "r1"
) -> HistoryV3Export:
    record = {
        "simulation_run_id": run_id,
        "canonical_references": {
            "binding_status": "BOUND",
            "lot": {"id": lot_id, "revision": revision},
            "serialized_component": {"id": component_id, "revision": revision},
        },
    }
    return HistoryV3Export(
        manifest={
            "provenance_class": "SYNTHETIC",
            "oracle_data_included": False,
            "core_binding_status": "BOUND",
            "runs": [{"simulation_run_id": run_id}],
        },
        records=(record,),
        manifest_sha256=hashlib.sha256((run_id + "-manifest").encode()).hexdigest(),
        event_history_sha256=hashlib.sha256((run_id + "-events").encode()).hexdigest(),
    )


def _lot_history_export(run_id: str, lot_id: str, component_id: str) -> HistoryV3Export:
    unbound_lot_event = {
        "simulation_run_id": run_id,
        "canonical_references": {
            "binding_status": "UNBOUND",
            "lot": {"id": lot_id, "revision": "lot-r1"},
            "serialized_component": None,
        },
    }
    bound_component_event = {
        "simulation_run_id": run_id,
        "canonical_references": {
            "binding_status": "BOUND",
            "lot": {"id": lot_id, "revision": "lot-r1"},
            "serialized_component": {"id": component_id, "revision": "component-r1"},
        },
    }
    return HistoryV3Export(
        manifest={
            "provenance_class": "SYNTHETIC",
            "oracle_data_included": False,
            "core_binding_status": "BOUND",
            "runs": [{"simulation_run_id": run_id}],
        },
        records=(unbound_lot_event, bound_component_event),
        manifest_sha256=hashlib.sha256((run_id + "-manifest").encode()).hexdigest(),
        event_history_sha256=hashlib.sha256((run_id + "-events").encode()).hexdigest(),
    )


def test_m2_lineage_grouping_keeps_repeated_lots_and_connected_components_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ai_intelligence.predictive.history_v3 as history_v3

    monkeypatch.setattr(history_v3, "m2_binding_gaps", lambda _: ())
    exports = (
        _bound_lineage_export("run-a", "lot-shared", "component-a"),
        _bound_lineage_export("run-b", "lot-shared", "component-b", revision="r2"),
        _bound_lineage_export("run-c", "lot-other", "component-b"),
    )

    groups = m2_lineage_groups_for_history_v3_exports(exports)

    assert groups[("run-a", "lot-shared")] == groups[("run-b", "lot-shared")]
    assert groups[("run-b", "lot-shared")] == groups[("run-c", "lot-other")]
    assert groups[("run-a", "lot-shared")].startswith("m2-lineage-v1:")
    assert dict(groups) == dict(m2_lineage_groups_for_history_v3_exports(exports[::-1]))


def test_m2_lineage_group_id_ignores_revisions_but_binds_canonical_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ai_intelligence.predictive.history_v3 as history_v3

    monkeypatch.setattr(history_v3, "m2_binding_gaps", lambda _: ())
    exports = (
        _bound_lineage_export("run-rev-a", "lot-stable", "component-stable"),
        _bound_lineage_export(
            "run-rev-b", "lot-stable", "component-stable", revision="r9"
        ),
    )

    groups = m2_lineage_groups_for_history_v3_exports(exports)

    assert groups[("run-rev-a", "lot-stable")] == groups[("run-rev-b", "lot-stable")]

    changed_identity = (
        _bound_lineage_export("run-rev-a", "lot-other", "component-stable"),
        _bound_lineage_export(
            "run-rev-b", "lot-other", "component-stable", revision="r9"
        ),
    )
    changed_groups = m2_lineage_groups_for_history_v3_exports(changed_identity)
    assert (
        groups[("run-rev-a", "lot-stable")]
        != changed_groups[("run-rev-a", "lot-other")]
    )


def test_m2_lineage_grouping_rejects_incomplete_canonical_component(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ai_intelligence.predictive.history_v3 as history_v3

    monkeypatch.setattr(history_v3, "m2_binding_gaps", lambda _: ())
    incomplete = _bound_lineage_export("run-a", "lot-a", "component-a")
    record = dict(incomplete.records[0])
    refs = dict(record["canonical_references"])
    refs["serialized_component"] = None
    record["canonical_references"] = refs
    incomplete = HistoryV3Export(
        manifest=incomplete.manifest,
        records=(record,),
        manifest_sha256=incomplete.manifest_sha256,
        event_history_sha256=incomplete.event_history_sha256,
    )

    with pytest.raises(HistoryV3Error, match="M2_LINEAGE_SERIALIZED_COMPONENT_MISSING"):
        m2_lineage_groups_for_history_v3_exports((incomplete,))


def test_m2_lineage_grouping_uses_bound_components_and_checks_lot_only_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ai_intelligence.predictive.history_v3 as history_v3

    monkeypatch.setattr(history_v3, "m2_binding_gaps", lambda _: ())
    export = _lot_history_export("run-a", "lot-a", "component-a")

    groups = m2_lineage_groups_for_history_v3_exports((export,))

    assert list(groups) == [("run-a", "lot-a")]
    assert groups[("run-a", "lot-a")].startswith("m2-lineage-v1:")


def test_m2_lineage_grouping_rejects_conflicting_unbound_lot_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ai_intelligence.predictive.history_v3 as history_v3

    monkeypatch.setattr(history_v3, "m2_binding_gaps", lambda _: ())
    export = _lot_history_export("run-a", "lot-a", "component-a")
    conflicting_record = dict(export.records[0])
    conflicting_refs = dict(conflicting_record["canonical_references"])
    conflicting_refs["lot"] = {"id": "lot-b", "revision": "lot-r1"}
    conflicting_record["canonical_references"] = conflicting_refs
    export = HistoryV3Export(
        manifest=export.manifest,
        records=(conflicting_record, export.records[1]),
        manifest_sha256=export.manifest_sha256,
        event_history_sha256=export.event_history_sha256,
    )

    with pytest.raises(HistoryV3Error, match="M2_LINEAGE_LOT_ID_CONFLICT"):
        m2_lineage_groups_for_history_v3_exports((export,))


def test_m2_lineage_grouping_rejects_unbound_component_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ai_intelligence.predictive.history_v3 as history_v3

    monkeypatch.setattr(history_v3, "m2_binding_gaps", lambda _: ())
    export = _lot_history_export("run-a", "lot-a", "component-a")
    unbound_record = dict(export.records[0])
    unbound_refs = dict(unbound_record["canonical_references"])
    unbound_refs["serialized_component"] = {
        "id": "component-unbound",
        "revision": "component-r1",
    }
    unbound_record["canonical_references"] = unbound_refs
    export = HistoryV3Export(
        manifest=export.manifest,
        records=(unbound_record, export.records[1]),
        manifest_sha256=export.manifest_sha256,
        event_history_sha256=export.event_history_sha256,
    )

    with pytest.raises(HistoryV3Error, match="M2_LINEAGE_UNBOUND_COMPONENT_REFERENCE"):
        m2_lineage_groups_for_history_v3_exports((export,))


def test_loads_exact_v3_manifest_and_jsonl_without_inventing_bindings(
    tmp_path: Path,
) -> None:
    bundle = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = bundle["runs"][0]
    assert isinstance(run, dict)
    export = load_history_v3_export(_write_export(tmp_path, [_record(run)]))

    assert len(export.records) == 1
    assert m2_binding_gaps(export) == ("M2_AUTHENTICATED_PROCESS_COMPLETION_MISSING",)
    assert "M3_AUTHENTICATED_VISION_JOIN_REQUIRED" in m3_binding_gaps(export)


def test_m2_split_manifest_id_is_bound_to_exact_export_manifest(
    tmp_path: Path,
) -> None:
    bundle = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = bundle["runs"][0]
    assert isinstance(run, dict)
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    first_dir.mkdir()
    second_dir.mkdir()
    first = load_history_v3_export(_write_export(first_dir, [_record(run)]))
    second_record = _record(run)
    event = second_record["event"]
    assert isinstance(event, dict)
    event["attributes"] = {"test_variant": "two"}
    second = load_history_v3_export(_write_export(second_dir, [second_record]))

    assert m2_split_manifest_id_for_export(first) == (
        f"m2-history-v3-{first.manifest_sha256[:16]}"
    )
    assert m2_split_manifest_id_for_export(first) != (
        m2_split_manifest_id_for_export(second)
    )


def test_validation_summary_reports_byte_hashes_exact_run_context_and_binding_gaps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = bundle["runs"][0]
    assert isinstance(run, dict)
    export_dir = _write_export(tmp_path, [_record(run)])
    event_bytes = (export_dir / "events.jsonl").read_bytes()
    manifest_bytes = (export_dir / "manifest.json").read_bytes()

    summary = history_v3_validation_summary(export_dir)

    assert summary["schema_validation"] == "PASS"
    assert summary["manifest_sha256"] == hashlib.sha256(manifest_bytes).hexdigest()
    assert summary["event_history_sha256"] == hashlib.sha256(event_bytes).hexdigest()
    assert summary["record_count"] == 1
    assert summary["run_count"] == 1
    assert summary["m2_binding_ready"] is False
    assert summary["training_eligibility"] == "NOT_ASSESSED_BY_SCHEMA_VALIDATION"
    run_summary = summary["runs"][0]
    assert run_summary["world_id"] == run["world_id"]
    assert run_summary["branch_id"] == run["branch_id"]
    assert run_summary["scenario_revision_sha256"] == run["scenario_revision_sha256"]
    assert run_summary["simulation_run_id"] == run["simulation_run_id"]

    namespace = runpy.run_path(
        str(ROOT / "services/ai-intelligence/scripts/validate_history_v3_export.py")
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["validate_history_v3_export", "--export-dir", str(export_dir)],
    )
    assert namespace["main"]() == 0
    cli_summary = json.loads(capsys.readouterr().out)
    assert cli_summary["manifest_sha256"] == summary["manifest_sha256"]

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "validate_history_v3_export",
            "--export-dir",
            str(export_dir),
            "--require-m2-bindings",
        ],
    )
    assert namespace["main"]() == 2


def test_rejects_duplicate_event_indexes_even_when_digests_are_consistent(
    tmp_path: Path,
) -> None:
    bundle = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = bundle["runs"][0]
    assert isinstance(run, dict)
    duplicated = _record(run)
    _write_export(tmp_path, [duplicated, copy.deepcopy(duplicated)])

    with pytest.raises(HistoryV3Error, match="RUN_EVENT_ORDER_OR_INDEX_MISMATCH"):
        load_history_v3_export(tmp_path)


def test_rejects_event_stream_tampering_before_contract_use(tmp_path: Path) -> None:
    bundle = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = bundle["runs"][0]
    assert isinstance(run, dict)
    _write_export(tmp_path, [_record(run)])
    (tmp_path / "events.jsonl").write_bytes(b"{}\n")

    with pytest.raises(HistoryV3Error, match="EVENT_STREAM_DIGEST_MISMATCH"):
        load_history_v3_export(tmp_path)


def test_unbound_contract_export_is_not_m2_eligible(tmp_path: Path) -> None:
    bundle = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = bundle["runs"][0]
    assert isinstance(run, dict)
    export = load_history_v3_export(_write_export(tmp_path, [_record(run)]))

    assert len(export.records) == 1
    assert export.manifest["core_binding_status"] == "UNBOUND"
    assert m2_binding_gaps(export) == ("M2_AUTHENTICATED_PROCESS_COMPLETION_MISSING",)
    assert "M3_SERIALIZED_COMPONENT_HISTORY_MISSING" in m3_binding_gaps(export)
    assert "M3_AUTHENTICATED_VISION_JOIN_REQUIRED" in m3_binding_gaps(export)


def test_m2_dataset_builder_rejects_unbound_contract_before_training(
    tmp_path: Path,
) -> None:
    bundle = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = bundle["runs"][0]
    assert isinstance(run, dict)
    export = load_history_v3_export(_write_export(tmp_path, [_record(run)]))
    with pytest.raises(
        HistoryV3Error,
        match="M2_BINDING_GAPS:M2_AUTHENTICATED_PROCESS_COMPLETION_MISSING",
    ):
        build_m2_dataset_from_history_v3(
            export,
            nominal_remaining_work_by_route={("SIM-HISTORY-ROUTE-001", "route-r1"): 4},
            nominal_work_profile_sha256=hashlib.sha256(
                b"test-only-profile"
            ).hexdigest(),
            feature_set_version="m2-history-v3-features-v1",
            label_definition_version="remaining-cycle-time-v1",
            split_id="m2-history-20261219-001",
        )
