from __future__ import annotations

import json
from typing import Any

import pytest
from cap_demo_runtime.core_history_export_cli import write_bundle


def bundle() -> dict[str, Any]:
    return {
        "schema_version": "simulator.operational-history-export.v3",
        "provenance_class": "SYNTHETIC",
        "oracle_data_included": False,
        "event_history_sha256": "a" * 64,
        "core_binding_status": "UNBOUND",
        "runs": [],
        "records": [{"simulation_run_id": "run-1", "event_index": 0}],
    }


def test_v3_writer_publishes_records_and_manifest_without_inline_records(tmp_path):
    output = tmp_path / "run"
    write_bundle(bundle(), output)

    records = [
        json.loads(line) for line in (output / "events.jsonl").read_text().splitlines()
    ]
    manifest = json.loads((output / "manifest.json").read_text())
    assert records == [{"simulation_run_id": "run-1", "event_index": 0}]
    assert manifest["schema_version"] == "simulator.operational-history-export.v3"
    assert manifest["core_binding_status"] == "UNBOUND"
    assert "records" not in manifest


def test_v3_writer_refuses_to_overwrite_existing_event_history(tmp_path):
    output = tmp_path / "run"
    write_bundle(bundle(), output)
    event_path = output / "events.jsonl"
    before = event_path.read_bytes()

    with pytest.raises(FileExistsError):
        write_bundle(bundle(), output)

    assert event_path.read_bytes() == before
