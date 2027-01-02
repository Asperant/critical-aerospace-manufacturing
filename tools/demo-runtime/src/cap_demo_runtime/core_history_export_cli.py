"""Export Simulator history bound only to authenticated canonical Core snapshots.

Run inside the `demo-simulator-producer` container so the exact
`cap-simulator-history` credentials supplied by Compose remain scoped to the
read-only Core identity query. Outputs are immutable and written outside the repo.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from manufacturing_simulator.scenario_library import (
    SCENARIO_REGISTRY,
    SEED_SET_REGISTRY,
    ScenarioLibraryError,
)
from manufacturing_simulator.serialization import canonical_bytes

from .core_history_export import (
    export_core_bound_component_history,
    export_core_bound_history,
    export_history_with_core_snapshots,
)
from .core_history_scenario import (
    CORE_BOUND_COMPONENT_HISTORY_SCENARIO_ID,
    CORE_BOUND_COMPONENT_HISTORY_SCENARIO_VERSION,
    CORE_BOUND_HISTORY_SCENARIO_ID,
    CORE_BOUND_HISTORY_SCENARIO_VERSION,
)
from .core_identity import AccessTokenSource, CoreIdentitySnapshotHttpSource
from .export_telemetry import observed_export
from .service_auth import simulator_identity_core_credentials


def export_bundle(
    *,
    scenario_id: str,
    scenario_version: str,
    seed_set_id: str,
    seed_set_version: str,
    core_order_id: str,
    branch_id: str,
    world_id: str = "DEMO-WORLD",
    core_url: str,
    tokens: AccessTokenSource,
) -> dict[str, Any]:
    """Query Core for each exact run and return the v3 Simulator artifact."""
    seed_set = SEED_SET_REGISTRY.get(seed_set_id, seed_set_version)
    source = CoreIdentitySnapshotHttpSource(core_url=core_url, tokens=tokens)
    try:
        if (
            scenario_id == CORE_BOUND_HISTORY_SCENARIO_ID
            and scenario_version == CORE_BOUND_HISTORY_SCENARIO_VERSION
        ):
            return export_core_bound_history(
                seed_set,
                core_order_id=core_order_id,
                world_id=world_id,
                branch_id=branch_id,
                source=source,
            )
        if (
            scenario_id == CORE_BOUND_COMPONENT_HISTORY_SCENARIO_ID
            and scenario_version == CORE_BOUND_COMPONENT_HISTORY_SCENARIO_VERSION
        ):
            return export_core_bound_component_history(
                seed_set,
                core_order_id=core_order_id,
                world_id=world_id,
                branch_id=branch_id,
                source=source,
            )
        scenario = SCENARIO_REGISTRY.get(scenario_id, scenario_version)
        return export_history_with_core_snapshots(
            scenario,
            seed_set,
            core_order_id=core_order_id,
            branch_id=branch_id,
            source=source,
        )
    finally:
        source.close()


def write_bundle(bundle: dict[str, Any], output_dir: Path) -> None:
    """Write a complete v3 bundle using exclusive file creation."""
    records = bundle.get("records")
    if not isinstance(records, list):
        raise ScenarioLibraryError("history bundle has no record list")
    output_dir.mkdir(parents=True, exist_ok=True)
    event_path = output_dir / "events.jsonl"
    manifest_path = output_dir / "manifest.json"
    event_bytes = b"".join(canonical_bytes(record) + b"\n" for record in records)
    manifest = {key: value for key, value in bundle.items() if key != "records"}
    manifest_bytes = canonical_bytes(manifest) + b"\n"
    with event_path.open("xb") as stream:
        stream.write(event_bytes)
    try:
        with manifest_path.open("xb") as stream:
            stream.write(manifest_bytes)
    except BaseException:
        event_path.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario-id", required=True)
    parser.add_argument("--scenario-version", required=True)
    parser.add_argument("--seed-set-id", required=True)
    parser.add_argument("--seed-set-version", required=True)
    parser.add_argument("--core-order-id", required=True)
    parser.add_argument("--branch-id", default="PRIMARY")
    parser.add_argument(
        "--world-id", default=os.environ.get("CAP_WORLD_ID", "DEMO-WORLD")
    )
    parser.add_argument(
        "--core-url", default=os.environ.get("CAP_CORE_URL", "http://demo-core:8081")
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    with observed_export("core_v3") as observation:
        try:
            bundle = export_bundle(
                scenario_id=args.scenario_id,
                scenario_version=args.scenario_version,
                seed_set_id=args.seed_set_id,
                seed_set_version=args.seed_set_version,
                core_order_id=args.core_order_id,
                branch_id=args.branch_id,
                world_id=args.world_id,
                core_url=args.core_url,
                tokens=simulator_identity_core_credentials(),
            )
            records = bundle.get("records")
            if isinstance(records, list):
                observation.event_count = len(records)
            write_bundle(bundle, args.output_dir)
        except (ScenarioLibraryError, OSError, ValueError, RuntimeError) as exc:
            parser.error(str(exc))
    print(
        json.dumps(
            {
                "output_dir": str(args.output_dir),
                "schema_version": bundle["schema_version"],
                "event_count": len(bundle["records"]),
                "event_history_sha256": bundle["event_history_sha256"],
                "core_binding_status": bundle["core_binding_status"],
                "provenance_class": bundle["provenance_class"],
                "oracle_data_included": bundle["oracle_data_included"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
