"""CLI for immutable versioned synthetic operational-history exports."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from manufacturing_simulator.scenario_library import (
    SCENARIO_REGISTRY,
    SEED_SET_REGISTRY,
    ScenarioLibraryError,
    export_jsonl,
    export_operational_history,
)
from manufacturing_simulator.serialization import canonical_bytes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario-id", required=True)
    parser.add_argument("--scenario-version", required=True)
    parser.add_argument("--seed-set-id", required=True)
    parser.add_argument("--seed-set-version", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    try:
        scenario = SCENARIO_REGISTRY.get(args.scenario_id, args.scenario_version)
        seed_set = SEED_SET_REGISTRY.get(args.seed_set_id, args.seed_set_version)
        bundle = export_operational_history(scenario, seed_set)
        event_bytes = export_jsonl(bundle)
        manifest = {key: value for key, value in bundle.items() if key != "records"}
        manifest_bytes = canonical_bytes(manifest) + b"\n"
        args.output_dir.mkdir(parents=True, exist_ok=True)
        # Exclusive creation prevents a generated DatasetVersion from being overwritten.
        with (args.output_dir / "events.jsonl").open("xb") as output:
            output.write(event_bytes)
        with (args.output_dir / "manifest.json").open("xb") as output:
            output.write(manifest_bytes)
    except (ScenarioLibraryError, FileExistsError, OSError) as exc:
        parser.error(str(exc))
    print(
        json.dumps(
            {
                "output_dir": str(args.output_dir),
                "event_count": sum(run["event_count"] for run in bundle["runs"]),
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
