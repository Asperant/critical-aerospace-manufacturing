"""Validate a Simulator v3 history export without training or altering it."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ai_intelligence.predictive.history_v3 import (
    HistoryV3Error,
    history_v3_validation_summary,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-dir", type=Path, required=True)
    parser.add_argument(
        "--require-m2-bindings",
        action="store_true",
        help="return a failure exit when a structurally valid export lacks M2 bindings",
    )
    args = parser.parse_args()
    try:
        summary = history_v3_validation_summary(args.export_dir)
    except HistoryV3Error as error:
        parser.error(f"Simulator v3 export validation failed: {error.code}")
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    if args.require_m2_bindings and not summary["m2_binding_ready"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
