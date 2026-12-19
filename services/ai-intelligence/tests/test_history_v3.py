from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest
from ai_intelligence.predictive.history_v3 import (
    HistoryV3Error,
    load_history_v3_export,
    m2_binding_gaps,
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


def test_loads_exact_v3_manifest_and_jsonl_without_inventing_bindings(
    tmp_path: Path,
) -> None:
    bundle = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = bundle["runs"][0]
    assert isinstance(run, dict)
    export = load_history_v3_export(_write_export(tmp_path, [_record(run)]))

    assert len(export.records) == 1
    assert m2_binding_gaps(export) == ("M2_CORE_BOUND_LOT_RECORDS_MISSING",)
    assert "M3_AUTHENTICATED_VISION_JOIN_REQUIRED" in m3_binding_gaps(export)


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
