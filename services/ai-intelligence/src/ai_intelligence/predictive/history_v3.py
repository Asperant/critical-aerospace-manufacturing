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
    manifest = _read_json(root / "manifest.json", "MANIFEST_UNREADABLE")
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
    )


def m2_binding_gaps(export: HistoryV3Export) -> tuple[str, ...]:
    """Return exact missing product-family/route bindings required for M2."""
    gaps: set[str] = set()
    bound_lot_records = 0
    for record in export.records:
        references = record.get("canonical_references")
        if not isinstance(references, Mapping) or references.get("lot") is None:
            continue
        bound_lot_records += 1
        for name in ("product_family", "route", "operation"):
            reference = references.get(name)
            if (
                not isinstance(reference, Mapping)
                or not isinstance(reference.get("id"), str)
                or not reference.get("id")
                or not isinstance(reference.get("revision"), str)
                or not reference.get("revision")
            ):
                gaps.add(f"M2_{name.upper()}_REFERENCE_MISSING")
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
    if bound_lot_records == 0:
        gaps.add("M2_CORE_BOUND_LOT_RECORDS_MISSING")
    return tuple(sorted(gaps))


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
