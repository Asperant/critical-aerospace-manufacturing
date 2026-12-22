"""CLI for immutable versioned synthetic operational-history exports."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from manufacturing_simulator.observability import (
    configure_simulator_telemetry,
    correlation,
    record_history_export,
    traced_operation,
)
from manufacturing_simulator.scenario_library import (
    SCENARIO_REGISTRY,
    SEED_SET_REGISTRY,
    ScenarioLibraryError,
    export_jsonl,
    export_operational_history,
    export_operational_history_v2,
)
from manufacturing_simulator.serialization import canonical_bytes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario-id", required=True)
    parser.add_argument("--scenario-version", required=True)
    parser.add_argument("--seed-set-id", required=True)
    parser.add_argument("--seed-set-version", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--contract-version", choices=("1", "2"), default="1")
    args = parser.parse_args()

    telemetry = configure_simulator_telemetry(stream=sys.stderr)
    cid = correlation()
    started = time.perf_counter()
    try:
        with traced_operation(
            "simulator.history_export",
            correlation_id=cid,
            attributes={"contract_version": args.contract_version},
        ):
            try:
                scenario = SCENARIO_REGISTRY.get(
                    args.scenario_id, args.scenario_version
                )
                seed_set = SEED_SET_REGISTRY.get(
                    args.seed_set_id, args.seed_set_version
                )
                if args.contract_version == "2":
                    bundle = export_operational_history_v2(scenario, seed_set)
                else:
                    bundle = export_operational_history(scenario, seed_set)
                event_bytes = export_jsonl(bundle)
                manifest = {
                    key: value for key, value in bundle.items() if key != "records"
                }
                manifest_bytes = canonical_bytes(manifest) + b"\n"
                args.output_dir.mkdir(parents=True, exist_ok=True)
                # Exclusive creation prevents a generated DatasetVersion from being overwritten.
                with (args.output_dir / "events.jsonl").open("xb") as output:
                    output.write(event_bytes)
                with (args.output_dir / "manifest.json").open("xb") as output:
                    output.write(manifest_bytes)
            except (ScenarioLibraryError, FileExistsError, OSError) as exc:
                record_history_export(
                    correlation_id=cid,
                    contract_version=args.contract_version,
                    outcome="FAILED",
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                    error_code="SIMULATOR_HISTORY_EXPORT_ERROR",
                )
                parser.error(str(exc))
        event_count = sum(run["event_count"] for run in bundle["runs"])
        record_history_export(
            correlation_id=cid,
            contract_version=args.contract_version,
            outcome="SUCCEEDED",
            duration_ms=(time.perf_counter() - started) * 1000.0,
            event_count=event_count,
        )
    finally:
        telemetry.shutdown()

    print(
        json.dumps(
            {
                "output_dir": str(args.output_dir),
                "event_count": event_count,
                "event_history_sha256": bundle["event_history_sha256"],
                "provenance_class": bundle["provenance_class"],
                "oracle_data_included": bundle["oracle_data_included"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
