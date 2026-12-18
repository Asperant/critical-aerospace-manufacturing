"""M1 export adaptation tests; these fixtures test mapping, not model performance."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from ai_intelligence.predictive.dataset import M1DataError, Partition
from ai_intelligence.predictive.m1_history import build_m1_dataset


def _fixture_export(directory: Path) -> Path:
    records: list[dict[str, Any]] = []
    run_rows: list[dict[str, Any]] = []
    for seed in (7, 19, 43, 101):
        run_id = f"simrun-{seed}"
        rows = []
        for index, (tick, kind) in enumerate(
            (
                (0, "DISPATCH_STARTED"),
                (10, "EQUIPMENT_FAILED"),
                (20, "EQUIPMENT_REPAIRED"),
                (50, "PROCESS_COMPLETED"),
            )
        ):
            rows.append(
                {
                    "provenance_class": "SYNTHETIC",
                    "scenario_id": "synthetic-test",
                    "scenario_version": "1.0.0",
                    "scenario_family": "failure",
                    "scenario_config_sha256": "sha256:" + "a" * 64,
                    "seed_set_id": "test-seeds",
                    "seed_set_version": "1.0.0",
                    "seed": seed,
                    "simulator_version": "opsem-1",
                    "simulation_time_unit": "us",
                    "world_id": "SYNTHETIC-WORLD",
                    "simulation_run_id": run_id,
                    "scenario_revision_sha256": "sha256:" + "a" * 64,
                    "event_index": index,
                    "simulation_time": {"tick": tick, "unit": "us"},
                    "canonical_references": {"binding_status": "UNBOUND"},
                    "event": {
                        "kind": kind,
                        "time": tick,
                        "world_id": "SYNTHETIC-WORLD",
                        "correlation_id": "MILL-A",
                        "provenance": "SIMULATION",
                        "attributes": {"machine_id": "MILL-A"},
                    },
                }
            )
        lines = [
            json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
            for row in rows
        ]
        run_digest = hashlib.sha256(b"".join(lines)).hexdigest()
        records.extend(rows)
        run_rows.append(
            {
                "scenario_id": "synthetic-test",
                "scenario_version": "1.0.0",
                "seed_set_id": "test-seeds",
                "seed_set_version": "1.0.0",
                "seed": seed,
                "world_id": "SYNTHETIC-WORLD",
                "simulator_version": "opsem-1",
                "scenario_revision_sha256": "sha256:" + "a" * 64,
                "simulation_run_id": run_id,
                "simulation_time": {"start_tick": 0, "horizon_tick": 200, "unit": "us"},
                "event_count": len(rows),
                "event_history_sha256": run_digest,
            }
        )
    lines = [
        json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
        for row in records
    ]
    directory.mkdir()
    (directory / "events.jsonl").write_bytes(b"".join(lines))
    manifest = {
        "schema_version": "simulator.operational-history-export.v2",
        "provenance_class": "SYNTHETIC",
        "oracle_data_included": False,
        "scenario": {
            "scenario_id": "synthetic-test",
            "scenario_version": "1.0.0",
        },
        "seed_set": {
            "seed_set_id": "test-seeds",
            "seed_set_version": "1.0.0",
        },
        "event_history_sha256": hashlib.sha256(b"".join(lines)).hexdigest(),
        "runs": run_rows,
    }
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def test_m1_builder_keeps_run_groups_and_only_future_failure_labels(
    tmp_path: Path,
) -> None:
    dataset = build_m1_dataset(_fixture_export(tmp_path / "export"))

    assert len(dataset.source_runs) == 4
    assert {source.simulation_time_unit for source in dataset.source_runs} == {"us"}
    assert all(source.oracle_data_included is False for source in dataset.source_runs)
    assert all(source.provenance_class == "SYNTHETIC" for source in dataset.source_runs)
    assert {
        dataset.split_manifest.assignments[group]
        for group in dataset.split_manifest.assignments
    } == {
        Partition.TRAIN,
        Partition.VALIDATION,
        Partition.TEST,
    }
    short = next(target for target in dataset.targets if "short" in target.horizon_id)
    assert {row.outcomes[short.key].value for row in dataset.examples} == {True, False}
    assert all(row.machine_id == "simulator:MILL-A" for row in dataset.examples)


def test_m1_builder_rejects_digest_or_run_provenance_mismatch(tmp_path: Path) -> None:
    export_dir = _fixture_export(tmp_path / "export")
    event_path = export_dir / "events.jsonl"
    event_path.write_bytes(
        event_path.read_bytes().replace(b"SYNTHETIC-WORLD", b"OTHER-WORLD", 1)
    )

    with pytest.raises(M1DataError, match="digest"):
        build_m1_dataset(export_dir)


def test_m1_builder_rejects_oracle_export(tmp_path: Path) -> None:
    export_dir = _fixture_export(tmp_path / "export")
    manifest_path = export_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["oracle_data_included"] = True
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(M1DataError, match="Oracle-free"):
        build_m1_dataset(export_dir)
