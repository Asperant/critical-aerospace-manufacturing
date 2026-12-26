"""Write a RealismReport and, separately, the raw events behind it.

python -m manufacturing_simulator.realism --run-id ID --report FILE --raw FILE.gz
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import platform
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from manufacturing_simulator.realism.report import validate

PACKAGE = Path(__file__).resolve().parents[1]


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", *args], cwd=PACKAGE, capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return done.stdout.strip()


def source_identity() -> dict[str, Any]:
    tree = hashlib.sha256()
    for path in sorted(PACKAGE.rglob("*.py")):
        tree.update(path.relative_to(PACKAGE).as_posix().encode() + b"\0")
        tree.update(path.read_bytes())
    status = _git("status", "--porcelain", "--", ".")
    return {
        "base_commit": _git("rev-parse", "HEAD"),
        "package_dirty": None if status is None else bool(status),
        "package_sha256": tree.hexdigest(),
        "simulator_version": "opsem-1",
        "evaluator_version": "wp-sim-009/1.0.0",
        "python": platform.python_version(),
        "numpy": np.__version__,
        "platform": platform.platform(),
        "release_manifest_id": None,
        "environment_id": None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="manufacturing_simulator.realism")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--raw", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.report.resolve() == args.raw.resolve():
        parser.error("--report and --raw must be different files")
    if args.report.exists() or args.raw.exists():
        parser.error("refusing to overwrite an existing report or raw artifact")

    identity = source_identity()
    identity["started_at"] = datetime.now(UTC).isoformat()
    run = validate(args.run_id, identity)

    args.raw.parent.mkdir(parents=True, exist_ok=True)
    with (
        gzip.GzipFile(args.raw, "xb") as compressed,
        io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as handle,
    ):
        for case in run.cases:
            for arm, outcomes in case.arms.items():
                for outcome in outcomes:
                    row = {
                        "case_id": case.case_id,
                        "arm": arm,
                        "seed": outcome.seed,
                        "events_sha256": outcome.events_sha256,
                        "events": outcome.events,
                        "violations": outcome.violations,
                    }
                    handle.write(json.dumps(row, sort_keys=True) + "\n")
    document = run.report()
    document["raw_artifact"] = {
        "name": args.raw.name,
        "sha256": hashlib.sha256(args.raw.read_bytes()).hexdigest(),
    }
    document["finished_at"] = datetime.now(UTC).isoformat()
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    for case in run.cases:
        print(case.case_id, case.disposition, *case.failures[:3])
    print(
        "exploratory",
        run.result,
        "level",
        document["realism_level"],
        "formal NOT_MET",
    )
    return 0 if run.result != "FAIL" else 1


if __name__ == "__main__":
    raise SystemExit(main())
