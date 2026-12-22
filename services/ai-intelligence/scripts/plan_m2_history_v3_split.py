"""Emit canonical M2 lineage groups for an explicit v2 split decision."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from ai_intelligence.predictive.history_v3 import (
    HistoryV3Error,
    load_history_v3_export,
    m2_binding_gaps,
    m2_lineage_groups_for_history_v3_exports,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-dir", type=Path, action="append", required=True)
    args = parser.parse_args()
    try:
        exports = tuple(load_history_v3_export(path) for path in args.export_dir)
        for export in exports:
            if export.manifest.get("provenance_class") != "SYNTHETIC":
                raise HistoryV3Error("SYNTHETIC_EXPORT_REQUIRED")
            if export.manifest.get("oracle_data_included") is not False:
                raise HistoryV3Error("ORACLE_DATA_DENIED")
            gaps = m2_binding_gaps(export)
            if gaps:
                raise HistoryV3Error("M2_BINDING_GAPS:" + ",".join(gaps))
        groups = m2_lineage_groups_for_history_v3_exports(exports)
    except HistoryV3Error as error:
        parser.error(str(error))

    members: dict[str, list[dict[str, str]]] = defaultdict(list)
    for (run_id, lot_id), group_id in sorted(groups.items()):
        members[group_id].append({"simulation_run_id": run_id, "lot_id": lot_id})
    payload: dict[str, Any] = {
        "schema_version": "m2-lineage-split-plan.v1",
        "grouping_policy_version": "m2-canonical-lot-component-lineage-v1",
        "source_export_hashes": [
            [export.manifest_sha256, export.event_history_sha256]
            for export in exports
        ],
        "groups": [
            {"group_id": group_id, "samples": samples}
            for group_id, samples in sorted(members.items())
        ],
        "partition_assignments": "NOT_ASSIGNED",
        "final_partition_assigned": False,
    }
    print(json.dumps(payload, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
