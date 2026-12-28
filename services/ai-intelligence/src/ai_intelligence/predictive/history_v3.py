"""Strict reader and eligibility checks for Simulator history export v3.

The producer writes an immutable ``manifest.json`` plus ``events.jsonl``. This
module reconstructs the registered v3 bundle without repairing producer data,
then verifies the raw stream, every run digest, ordering, and exact run context.
It deliberately does not infer Core or Vision identity bindings.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError

from ai_intelligence.predictive.m2 import (
    M2Dataset,
    M2Example,
    M2Feature,
    M2FeatureOrigin,
    M2Outcome,
    M2Partition,
    M2SplitManifest,
    M2Target,
)


class HistoryV3Error(ValueError):
    """A v3 export is malformed, inconsistent, or ineligible for consumption."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class HistoryV3Export:
    """Validated bundle with immutable top-level fields and record sequence."""

    manifest: Mapping[str, Any]
    records: tuple[Mapping[str, Any], ...]
    manifest_sha256: str
    event_history_sha256: str


def _canonical_record(record: Mapping[str, Any]) -> bytes:
    try:
        return json.dumps(
            record,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as error:
        raise HistoryV3Error("RECORD_NOT_CANONICAL_JSON") from error


def _schema_path() -> Path:
    return (
        Path(__file__).resolve().parents[5]
        / "services/manufacturing-simulator/contracts/v3/operational-history-export.v3.schema.json"
    )


def _read_json(path: Path, code: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise HistoryV3Error(code) from error
    if not isinstance(value, dict):
        raise HistoryV3Error(code)
    return value


def load_history_v3_export(export_dir: Path) -> HistoryV3Export:
    """Load and validate one on-disk export without normalizing bad evidence."""
    root = Path(export_dir)
    manifest_path = root / "manifest.json"
    try:
        manifest_bytes = manifest_path.read_bytes()
    except OSError as error:
        raise HistoryV3Error("MANIFEST_UNREADABLE") from error
    try:
        manifest = json.loads(manifest_bytes)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise HistoryV3Error("MANIFEST_UNREADABLE") from error
    if not isinstance(manifest, dict):
        raise HistoryV3Error("MANIFEST_UNREADABLE")
    try:
        event_bytes = (root / "events.jsonl").read_bytes()
    except OSError as error:
        raise HistoryV3Error("EVENT_STREAM_UNREADABLE") from error

    if hashlib.sha256(event_bytes).hexdigest() != manifest.get("event_history_sha256"):
        raise HistoryV3Error("EVENT_STREAM_DIGEST_MISMATCH")

    records: list[dict[str, Any]] = []
    lines = event_bytes.splitlines(keepends=True)
    for line in lines:
        if not line.endswith(b"\n") or line == b"\n":
            raise HistoryV3Error("EVENT_STREAM_LINE_INVALID")
        try:
            value = json.loads(line)
        except (UnicodeError, json.JSONDecodeError) as error:
            raise HistoryV3Error("EVENT_RECORD_UNREADABLE") from error
        if not isinstance(value, dict) or _canonical_record(value) + b"\n" != line:
            raise HistoryV3Error("EVENT_RECORD_NOT_CANONICAL")
        records.append(value)

    bundle = {**manifest, "records": records}
    try:
        schema = json.loads(_schema_path().read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(bundle)
    except (OSError, UnicodeError, json.JSONDecodeError, SchemaError) as error:
        raise HistoryV3Error("V3_SCHEMA_UNAVAILABLE_OR_INVALID") from error
    except ValidationError as error:
        raise HistoryV3Error("V3_SCHEMA_REJECTED") from error

    runs = manifest.get("runs")
    if not isinstance(runs, list) or not runs:
        raise HistoryV3Error("RUNS_REQUIRED")
    by_run: dict[str, list[tuple[dict[str, Any], bytes]]] = defaultdict(list)
    run_by_id: dict[str, dict[str, Any]] = {}
    for run in runs:
        if not isinstance(run, dict):
            raise HistoryV3Error("RUN_INVALID")
        run_id = run.get("simulation_run_id")
        if not isinstance(run_id, str) or not run_id or run_id in run_by_id:
            raise HistoryV3Error("RUN_ID_INVALID_OR_DUPLICATED")
        run_by_id[run_id] = run

    for record, line in zip(records, lines, strict=True):
        run_id = record.get("simulation_run_id")
        if not isinstance(run_id, str):
            raise HistoryV3Error("RECORD_RUN_UNKNOWN")
        run = run_by_id.get(run_id)
        if run is None:
            raise HistoryV3Error("RECORD_RUN_UNKNOWN")
        for field in (
            "scenario_id",
            "scenario_version",
            "seed_set_id",
            "seed_set_version",
            "seed",
            "world_id",
            "branch_id",
            "simulator_version",
            "scenario_revision_sha256",
            "simulation_run_id",
        ):
            if record.get(field) != run.get(field):
                raise HistoryV3Error("RECORD_RUN_CONTEXT_MISMATCH")
        if record.get("simulation_time_unit") != run.get("simulation_time", {}).get(
            "unit"
        ):
            raise HistoryV3Error("RECORD_TIME_UNIT_MISMATCH")
        by_run[run_id].append((record, line))

    for run_id, run in run_by_id.items():
        rows = by_run.get(run_id, [])
        if len(rows) != run.get("event_count"):
            raise HistoryV3Error("RUN_EVENT_COUNT_MISMATCH")
        if hashlib.sha256(b"".join(line for _, line in rows)).hexdigest() != run.get(
            "event_history_sha256"
        ):
            raise HistoryV3Error("RUN_EVENT_DIGEST_MISMATCH")
        if [record.get("event_index") for record, _ in rows] != list(range(len(rows))):
            raise HistoryV3Error("RUN_EVENT_ORDER_OR_INDEX_MISMATCH")

    immutable_manifest = MappingProxyType(dict(manifest))
    return HistoryV3Export(
        manifest=immutable_manifest,
        records=tuple(MappingProxyType(record) for record in records),
        manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        event_history_sha256=hashlib.sha256(event_bytes).hexdigest(),
    )


def history_v3_validation_summary(export_dir: Path) -> dict[str, Any]:
    """Return schema, byte-integrity and exact run bindings for a validated export.

    This reports M2 binding gaps separately from schema validity so a caller can
    distinguish a structurally valid export from data ready for training.
    """
    export = load_history_v3_export(export_dir)
    runs = export.manifest.get("runs")
    if not isinstance(runs, list):  # Defensive against a future schema change.
        raise HistoryV3Error("RUNS_REQUIRED")
    run_summaries = [
        {
            key: run.get(key)
            for key in (
                "scenario_id",
                "scenario_version",
                "seed_set_id",
                "seed_set_version",
                "seed",
                "world_id",
                "branch_id",
                "simulator_version",
                "scenario_revision_sha256",
                "simulation_run_id",
                "event_count",
                "event_history_sha256",
            )
        }
        for run in runs
    ]
    gaps = m2_binding_gaps(export)
    return {
        "schema_version": "m2-history-v3-validation-summary.v1",
        "export_schema_version": export.manifest.get("schema_version"),
        "schema_validation": "PASS",
        "manifest_sha256": export.manifest_sha256,
        "event_history_sha256": export.event_history_sha256,
        "record_count": len(export.records),
        "run_count": len(runs),
        "provenance_class": export.manifest.get("provenance_class"),
        "oracle_data_included": export.manifest.get("oracle_data_included"),
        "core_binding_status": export.manifest.get("core_binding_status"),
        "runs": run_summaries,
        "m2_binding_gaps": list(gaps),
        "m2_binding_ready": not gaps,
        "training_eligibility": "NOT_ASSESSED_BY_SCHEMA_VALIDATION",
    }


def m2_binding_gaps(export: HistoryV3Export) -> tuple[str, ...]:
    """Return missing canonical and authenticated operation bindings for M2."""
    gaps: set[str] = set()
    authenticated_process_completions = 0
    for record in export.records:
        references = record.get("canonical_references")
        if not isinstance(references, Mapping) or references.get("lot") is None:
            continue
        event = record.get("event")
        event_kind = event.get("kind") if isinstance(event, Mapping) else None
        binding_status = references.get("binding_status")
        if event_kind == "PROCESS_COMPLETED":
            if binding_status != "BOUND":
                gaps.add("M2_AUTHENTICATED_PROCESS_COMPLETION_MISSING")
            else:
                authenticated_process_completions += 1
        for name in ("product_family", "route"):
            reference = references.get(name)
            if (
                not isinstance(reference, Mapping)
                or not isinstance(reference.get("id"), str)
                or not reference.get("id")
                or not isinstance(reference.get("revision"), str)
                or not reference.get("revision")
            ):
                gaps.add(f"M2_{name.upper()}_REFERENCE_MISSING")
        attributes = event.get("attributes") if isinstance(event, Mapping) else None
        operation_required = event_kind in {
            "LOT_QUEUED",
            "DISPATCH_ACCEPTED",
            "DISPATCH_STARTED",
            "PROCESS_COMPLETED",
        }
        operation = references.get("operation")
        if operation_required and (
            not isinstance(operation, Mapping)
            or not isinstance(operation.get("id"), str)
            or not operation.get("id")
            or not isinstance(operation.get("revision"), str)
            or not operation.get("revision")
        ):
            gaps.add("M2_OPERATION_REFERENCE_MISSING")
        if operation_required and isinstance(attributes, Mapping):
            route_step = attributes.get("route_step")
            if not isinstance(operation, Mapping) or route_step != operation.get("id"):
                gaps.add("M2_OPERATION_ROUTE_STEP_MISMATCH")
        if event_kind == "PROCESS_COMPLETED" and binding_status == "BOUND":
            digest = record.get("core_snapshot_digest")
            run = next(
                (
                    item
                    for item in export.manifest.get("runs", [])
                    if item.get("simulation_run_id") == record.get("simulation_run_id")
                ),
                None,
            )
            if (
                run is None
                or not isinstance(digest, str)
                or digest not in run.get("core_snapshot_digests", [])
            ):
                gaps.add("M2_CORE_SNAPSHOT_BINDING_MISSING")
    if authenticated_process_completions == 0:
        gaps.add("M2_AUTHENTICATED_PROCESS_COMPLETION_MISSING")
    return tuple(sorted(gaps))


def m2_split_manifest_id_for_export(export: HistoryV3Export) -> str:
    """Derive an immutable SplitManifest ID from the exact export manifest hash."""
    return f"m2-history-v3-{export.manifest_sha256[:16]}"


def m2_split_manifest_id_for_exports(exports: tuple[HistoryV3Export, ...]) -> str:
    """Derive a stable v2 SplitManifest ID from every immutable source hash."""
    if not exports:
        raise HistoryV3Error("M2_LINEAGE_EXPORTS_REQUIRED")
    source_hashes = sorted(
        (item.manifest_sha256, item.event_history_sha256) for item in exports
    )
    digest = hashlib.sha256(
        json.dumps(source_hashes, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return f"m2-history-v3-lineage-{digest[:16]}"


def build_m2_dataset_from_history_v3(
    export: HistoryV3Export,
    *,
    nominal_remaining_work_by_route: Mapping[tuple[str, str], float],
    nominal_work_profile_sha256: str,
    feature_set_version: str,
    label_definition_version: str,
    split_id: str,
    split_version: str = "1",
    split_assignments: Mapping[str, M2Partition] | None = None,
    lineage_group_by_run_lot: Mapping[tuple[str, str], str] | None = None,
    source_export_hashes: tuple[tuple[str, str], ...] = (),
) -> M2Dataset:
    """Build a leakage-grouped M2 dataset from a verified lot-level v3 export.

    Nominal work is an explicit, versioned input from the active scenario profile;
    it is never inferred from the observed completion label. FINAL is not assigned.
    """
    import math

    from ai_intelligence.predictive.m2 import M2DataError

    gaps = m2_binding_gaps(export)
    if gaps:
        raise HistoryV3Error("M2_BINDING_GAPS:" + ",".join(gaps))
    if len(nominal_work_profile_sha256) != 64 or any(
        character not in "0123456789abcdef" for character in nominal_work_profile_sha256
    ):
        raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_DIGEST_INVALID")

    by_run: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for record in export.records:
        run_id = record.get("simulation_run_id")
        if not isinstance(run_id, str):
            raise HistoryV3Error("RECORD_RUN_UNKNOWN")
        by_run[run_id].append(record)

    samples: list[tuple[int, M2Example]] = []
    for run_id, records in by_run.items():
        lots: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for record in records:
            references = record.get("canonical_references")
            lot = references.get("lot") if isinstance(references, Mapping) else None
            if not isinstance(lot, Mapping) or not isinstance(lot.get("id"), str):
                raise HistoryV3Error("M2_LOT_REFERENCE_MISSING")
            lots[lot["id"]].append(record)

        for lot_id, lot_records in lots.items():
            first_refs = lot_records[0]["canonical_references"]
            assert isinstance(first_refs, Mapping)
            lot_ref = first_refs["lot"]
            family_ref = first_refs["product_family"]
            route_ref = first_refs["route"]
            assert isinstance(lot_ref, Mapping)
            assert isinstance(family_ref, Mapping)
            assert isinstance(route_ref, Mapping)
            for record in lot_records:
                references = record.get("canonical_references")
                event = record.get("event")
                attributes = (
                    event.get("attributes") if isinstance(event, Mapping) else None
                )
                if not isinstance(references, Mapping):
                    raise HistoryV3Error("M2_CANONICAL_REFERENCES_INVALID")
                for name, expected in (
                    ("lot", lot_ref),
                    ("product_family", family_ref),
                    ("route", route_ref),
                ):
                    actual = references.get(name)
                    if not isinstance(actual, Mapping) or (
                        actual.get("id"),
                        actual.get("revision"),
                    ) != (expected.get("id"), expected.get("revision")):
                        raise HistoryV3Error("M2_CANONICAL_REFERENCE_CONFLICT")
                if isinstance(attributes, Mapping) and attributes.get("lot_id") not in (
                    None,
                    lot_id,
                ):
                    raise HistoryV3Error("M2_EVENT_LOT_REFERENCE_MISMATCH")
            route_key = (str(route_ref["id"]), str(route_ref["revision"]))
            nominal = nominal_remaining_work_by_route.get(route_key)
            if (
                isinstance(nominal, bool)
                or not isinstance(nominal, int | float)
                or not math.isfinite(float(nominal))
                or float(nominal) < 0
            ):
                raise HistoryV3Error("M2_NOMINAL_WORK_PROFILE_MISSING_OR_INVALID")

            def kind(record: Mapping[str, Any]) -> str | None:
                event = record.get("event")
                value = event.get("kind") if isinstance(event, Mapping) else None
                return value if isinstance(value, str) else None

            def tick(record: Mapping[str, Any]) -> int:
                simulation_time = record.get("simulation_time")
                value = (
                    simulation_time.get("tick")
                    if isinstance(simulation_time, Mapping)
                    else None
                )
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise HistoryV3Error("M2_SIMULATION_TICK_INVALID")
                return value

            starts = sorted(
                (row for row in lot_records if kind(row) == "DISPATCH_STARTED"),
                key=lambda row: (tick(row), int(row.get("event_index", -1))),
            )
            completions = [row for row in lot_records if kind(row) == "LOT_COMPLETED"]
            releases = [row for row in lot_records if kind(row) == "LOT_RELEASED"]
            if not starts or len(releases) != 1 or len(completions) > 1:
                raise HistoryV3Error("M2_DECISION_OR_OUTCOME_EVENT_AMBIGUOUS")
            decision = starts[0]
            decision_refs = decision["canonical_references"]
            assert isinstance(decision_refs, Mapping)
            operation_ref = decision_refs.get("operation")
            if not isinstance(operation_ref, Mapping):
                raise HistoryV3Error("M2_OPERATION_REFERENCE_MISSING")
            decision_tick = tick(decision)
            release_tick = tick(releases[0])
            if decision_tick < release_tick:
                raise HistoryV3Error("M2_DECISION_PRECEDES_RELEASE")
            completion_tick = tick(completions[0]) if completions else None
            if completion_tick is not None and completion_tick <= decision_tick:
                raise HistoryV3Error("M2_COMPLETION_PRECEDES_DECISION")

            visible_records = [
                row
                for row in lot_records
                if tick(row) <= decision_tick
                and row.get("event_index", -1) <= decision.get("event_index", -1)
            ]
            observed_operation_starts = sum(
                kind(row) == "DISPATCH_STARTED" for row in visible_records
            )
            if observed_operation_starts != 1:
                raise HistoryV3Error("M2_POINT_IN_TIME_OPERATION_STATE_INVALID")
            unit = decision.get("simulation_time_unit")
            seed = decision.get("seed")
            if (
                not isinstance(unit, str)
                or isinstance(seed, bool)
                or not isinstance(seed, int)
            ):
                raise HistoryV3Error("M2_RUN_PROVENANCE_INVALID")
            scenario_id = decision.get("scenario_id")
            scenario_version = decision.get("scenario_version")
            config_digest = decision.get("scenario_revision_sha256")
            if not all(
                isinstance(value, str) and value
                for value in (scenario_id, scenario_version, config_digest)
            ):
                raise HistoryV3Error("M2_SCENARIO_PROVENANCE_INVALID")

            family_id = str(family_ref["id"])
            route_position = f"{operation_ref['id']}@{operation_ref['revision']}"
            feature_lineage = (
                f"{scenario_id}@{scenario_version}:{config_digest}",
                f"nominal-work-profile-sha256:{nominal_work_profile_sha256}",
                f"route:{route_key[0]}@{route_key[1]}",
                f"operation:{route_position}",
            )
            release_event = releases[0].get("event")
            release_attrs = (
                release_event.get("attributes")
                if isinstance(release_event, Mapping)
                else None
            )
            raw_due_at = (
                release_attrs.get("due_at")
                if isinstance(release_attrs, Mapping)
                else None
            )
            if raw_due_at is not None and (
                isinstance(raw_due_at, bool)
                or not isinstance(raw_due_at, int)
                or raw_due_at < 0
            ):
                raise HistoryV3Error("M2_RELEASE_DUE_AT_INVALID")
            due_date = raw_due_at
            due_date_known_at = release_tick if due_date is not None else None
            sample_id = f"{run_id}:{lot_id}"
            example = M2Example(
                sample_id=sample_id,
                lot_id=lot_id,
                simulation_run_id=run_id,
                prediction_time=decision_tick,
                feature_cutoff_time=decision_tick,
                simulation_time_unit=unit,
                route_position=route_position,
                product_family=family_id,
                nominal_remaining_work=M2Feature(
                    value=float(nominal),
                    observed_at=decision_tick,
                    origin=M2FeatureOrigin.ACTIVE_SCHEDULE,
                    derivation_lineage=feature_lineage,
                ),
                due_date=due_date,
                due_date_known_at=due_date_known_at,
                features={
                    "elapsed_since_release": M2Feature(
                        value=float(decision_tick - release_tick),
                        observed_at=decision_tick,
                        origin=M2FeatureOrigin.OBSERVED_OPERATIONAL,
                    ),
                    "nominal_remaining_work": M2Feature(
                        value=float(nominal),
                        observed_at=decision_tick,
                        origin=M2FeatureOrigin.ACTIVE_SCHEDULE,
                        derivation_lineage=feature_lineage,
                    ),
                },
                outcome=M2Outcome(completion_tick),
                lineage_group_id=(
                    lineage_group_by_run_lot.get((run_id, lot_id))
                    if lineage_group_by_run_lot is not None
                    else None
                ),
            )
            samples.append((seed, example))

    if len(samples) < 4:
        raise HistoryV3Error("M2_REQUIRES_FOUR_INDEPENDENT_RUN_LOT_GROUPS")
    if len({sample.sample_id for _, sample in samples}) != len(samples):
        raise HistoryV3Error("M2_SAMPLE_ID_DUPLICATED")
    ordered = sorted(samples, key=lambda pair: (pair[0], pair[1].split_group_id))
    if split_version not in {"1", "2"}:
        raise HistoryV3Error("M2_SPLIT_VERSION_UNSUPPORTED")
    groups = {example.split_group_id for _, example in ordered}
    if split_assignments is not None:
        assignments = {
            key: M2Partition(value) for key, value in split_assignments.items()
        }
        if groups != set(assignments):
            raise HistoryV3Error("M2_LINEAGE_SPLIT_ASSIGNMENTS_NOT_EXACT")
        if split_version != "2":
            raise HistoryV3Error("M2_LINEAGE_SPLIT_REQUIRES_V2")
        if {
            M2Partition.TRAIN,
            M2Partition.VALIDATION,
            M2Partition.CAL,
            M2Partition.TEST,
        } - set(assignments.values()):
            raise HistoryV3Error("M2_V2_SPLIT_REQUIRES_TRAIN_VALIDATION_CAL_AND_TEST")
        if M2Partition.FINAL in assignments.values():
            raise HistoryV3Error("M2_FINAL_ASSIGNMENT_FORBIDDEN")
    else:
        validation_count = (
            max(1, round(len(ordered) * 0.2))
            if split_version == "2"
            else max(2, round(len(ordered) * 0.2))
        )
        calibration_count = (
            max(2, round(len(ordered) * 0.2)) if split_version == "2" else 0
        )
        test_count = max(1, len(ordered) // 5)
        train_count = len(ordered) - validation_count - calibration_count - test_count
        if train_count < 1:
            raise HistoryV3Error("M2_SPLIT_REQUIRES_TRAIN_VALIDATION_AND_TEST_GROUPS")
        assignments = {}
        for index, (_, example) in enumerate(ordered):
            partition = (
                M2Partition.TRAIN
                if index < train_count
                else M2Partition.VALIDATION
                if index < train_count + validation_count
                else M2Partition.CAL
                if split_version == "2"
                and index < train_count + validation_count + calibration_count
                else M2Partition.TEST
            )
            assignments[example.split_group_id] = partition
    grouping_policy_version = (
        "m2-canonical-lot-component-lineage-v1"
        if lineage_group_by_run_lot is not None
        else "m2-run-lot-v1"
    )
    split = M2SplitManifest.build(
        split_id,
        split_version,
        assignments,
        grouping_policy_version=grouping_policy_version,
    )
    persisted_source_hashes = tuple(sorted(source_export_hashes)) or (
        (export.manifest_sha256, export.event_history_sha256),
    )
    source_identity = {
        "manifest": dict(export.manifest),
        "nominal_remaining_work_by_route": {
            f"{route_id}@{revision}": float(value)
            for (route_id, revision), value in sorted(
                nominal_remaining_work_by_route.items()
            )
        },
        "nominal_work_profile_sha256": nominal_work_profile_sha256,
        "feature_set_version": feature_set_version,
        "label_definition_version": label_definition_version,
        "split_manifest_sha256": split.manifest_sha256,
        "grouping_policy_version": grouping_policy_version,
        "source_export_hashes": [list(item) for item in persisted_source_hashes],
    }
    dataset_digest = hashlib.sha256(
        json.dumps(
            source_identity, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()
    try:
        target = M2Target(label_definition_version)
        dataset = M2Dataset(
            dataset_version=f"m2-history-v3:{dataset_digest}",
            feature_set_version=feature_set_version,
            target=target,
            split_manifest=split,
            examples=tuple(example for _, example in ordered),
            source_export_hashes=persisted_source_hashes,
            grouping_policy_version=grouping_policy_version,
        )
    except (TypeError, ValueError, M2DataError) as error:
        raise HistoryV3Error("M2_DATASET_CONSTRUCTION_FAILED") from error
    return dataset


def m2_lineage_groups_for_history_v3_exports(
    exports: tuple[HistoryV3Export, ...],
) -> Mapping[tuple[str, str], str]:
    """Bind run/lot samples to connected canonical lot/component lineage groups.

    Grouping uses canonical IDs (not revisions, seeds, export IDs, or branches),
    so every repeated lot and every component shared across lots remains together.
    Revisions and execution provenance remain in the immutable source exports.
    """
    if not exports:
        raise HistoryV3Error("M2_LINEAGE_EXPORTS_REQUIRED")
    run_ids: set[str] = set()
    parent: dict[str, str] = {}
    sample_nodes: dict[tuple[str, str], set[str]] = {}
    observed_lots_by_run: dict[str, set[str]] = defaultdict(set)
    bound_lots_by_run: dict[str, set[str]] = defaultdict(set)

    def find(node: str) -> str:
        parent.setdefault(node, node)
        if parent[node] != node:
            parent[node] = find(parent[node])
        return parent[node]

    def union(left: str, right: str) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[max(left_root, right_root)] = min(left_root, right_root)

    for export in exports:
        if (
            export.manifest.get("provenance_class") != "SYNTHETIC"
            or export.manifest.get("oracle_data_included") is not False
            or export.manifest.get("core_binding_status") != "BOUND"
        ):
            raise HistoryV3Error("M2_LINEAGE_EXPORT_NOT_AUTHENTICATED_SYNTHETIC")
        gaps = m2_binding_gaps(export)
        if gaps:
            raise HistoryV3Error("M2_BINDING_GAPS:" + ",".join(gaps))
        export_run_ids: set[str] = set()
        for run in export.manifest.get("runs", []):
            run_id = run.get("simulation_run_id") if isinstance(run, Mapping) else None
            if not isinstance(run_id, str) or run_id in run_ids:
                raise HistoryV3Error("M2_LINEAGE_RUN_ID_DUPLICATED_OR_INVALID")
            run_ids.add(run_id)
            export_run_ids.add(run_id)
        for record in export.records:
            run_id = record.get("simulation_run_id")
            references = record.get("canonical_references")
            if (
                not isinstance(run_id, str)
                or run_id not in export_run_ids
                or not isinstance(references, Mapping)
            ):
                raise HistoryV3Error("M2_LINEAGE_BINDING_INCOMPLETE")
            lot = references.get("lot")
            component = references.get("serialized_component")
            if (
                not isinstance(lot, Mapping)
                or not isinstance(lot.get("id"), str)
                or not lot["id"].strip()
                or not isinstance(lot.get("revision"), str)
                or not lot["revision"].strip()
            ):
                raise HistoryV3Error("M2_LINEAGE_LOT_MISSING")
            lot_id = str(lot["id"])
            observed_lots_by_run[run_id].add(lot_id)
            binding_status = references.get("binding_status")
            if binding_status == "UNBOUND":
                # Lot-level events may lack component-specific Core evidence.
                # Keep their raw lot identity as a consistency check only; it
                # cannot establish a split group without a BOUND component row.
                if component is not None:
                    raise HistoryV3Error("M2_LINEAGE_UNBOUND_COMPONENT_REFERENCE")
                continue
            if binding_status != "BOUND":
                raise HistoryV3Error("M2_LINEAGE_BINDING_STATUS_INVALID")
            if (
                not isinstance(component, Mapping)
                or not isinstance(component.get("id"), str)
                or not component["id"].strip()
                or not isinstance(component.get("revision"), str)
                or not component["revision"].strip()
            ):
                raise HistoryV3Error("M2_LINEAGE_SERIALIZED_COMPONENT_MISSING")
            component_id = str(component["id"])
            lot_node = "lot:" + lot_id
            component_node = "serialized_component:" + component_id
            union(lot_node, component_node)
            sample_nodes.setdefault((run_id, lot_id), set()).update(
                (lot_node, component_node)
            )
            bound_lots_by_run[run_id].add(lot_id)

    for run_id in run_ids:
        bound_lots = bound_lots_by_run.get(run_id, set())
        if not bound_lots:
            raise HistoryV3Error("M2_LINEAGE_BOUND_COMPONENTS_MISSING")
        if observed_lots_by_run.get(run_id, set()) != bound_lots:
            raise HistoryV3Error("M2_LINEAGE_LOT_ID_CONFLICT")

    members_by_root: dict[str, set[str]] = defaultdict(set)
    for node in parent:
        members_by_root[find(node)].add(node)
    group_by_root = {
        root: "m2-lineage-v1:"
        + hashlib.sha256(
            json.dumps(sorted(members), separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        for root, members in members_by_root.items()
    }
    result = {
        sample: group_by_root[find(next(iter(nodes)))]
        for sample, nodes in sample_nodes.items()
    }
    return MappingProxyType(result)


def build_m2_dataset_from_history_v3_exports(
    exports: tuple[HistoryV3Export, ...],
    *,
    nominal_remaining_work_by_route: Mapping[tuple[str, str], float],
    nominal_work_profile_sha256: str,
    feature_set_version: str,
    label_definition_version: str,
    split_id: str,
    split_assignments: Mapping[str, M2Partition],
) -> M2Dataset:
    """Persist a v2 dataset from multiple immutable, authenticated exports.

    Callers must provide the exact, versioned split decision. DatasetVersion binds
    every source manifest/event digest and the grouping policy; no FINAL group can
    enter this development dataset.
    """
    groups = m2_lineage_groups_for_history_v3_exports(exports)
    if len(
        {(item.manifest_sha256, item.event_history_sha256) for item in exports}
    ) != len(exports):
        raise HistoryV3Error("M2_LINEAGE_SOURCE_EXPORT_DUPLICATED")
    runs = [run for export in exports for run in export.manifest.get("runs", [])]
    records = tuple(record for export in exports for record in export.records)
    combined_manifest = {**dict(exports[0].manifest), "runs": runs}
    combined_export = HistoryV3Export(
        manifest=MappingProxyType(combined_manifest),
        records=records,
        manifest_sha256=hashlib.sha256(
            json.dumps(
                sorted(export.manifest_sha256 for export in exports),
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest(),
        event_history_sha256=hashlib.sha256(
            json.dumps(
                sorted(export.event_history_sha256 for export in exports),
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest(),
    )
    hashes = tuple(
        sorted(
            (export.manifest_sha256, export.event_history_sha256) for export in exports
        )
    )
    return build_m2_dataset_from_history_v3(
        combined_export,
        nominal_remaining_work_by_route=nominal_remaining_work_by_route,
        nominal_work_profile_sha256=nominal_work_profile_sha256,
        feature_set_version=feature_set_version,
        label_definition_version=label_definition_version,
        split_id=split_id,
        split_version="2",
        split_assignments=split_assignments,
        lineage_group_by_run_lot=groups,
        source_export_hashes=hashes,
    )


def m3_binding_gaps(export: HistoryV3Export) -> tuple[str, ...]:
    """Return M3 identity gaps; Vision join is always a separate required input."""
    gaps = set(m2_binding_gaps(export))
    component_records = 0
    for record in export.records:
        references = record.get("canonical_references")
        if not isinstance(references, Mapping) or references.get("lot") is None:
            continue
        component = references.get("serialized_component")
        if (
            isinstance(component, Mapping)
            and isinstance(component.get("id"), str)
            and component.get("id")
            and isinstance(component.get("revision"), str)
            and component.get("revision")
        ):
            component_records += 1
    if component_records == 0:
        gaps.add("M3_SERIALIZED_COMPONENT_HISTORY_MISSING")
    gaps.add("M3_AUTHENTICATED_VISION_JOIN_REQUIRED")
    return tuple(sorted(gaps))
