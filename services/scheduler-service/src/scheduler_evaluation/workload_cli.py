"""Opt-in command line for the raw workload measurement (WP-PERF-006).

    python -m scheduler_evaluation.workload_cli INPUT.json OUTPUT.json

``INPUT.json`` states everything: each workload's seed and composition, the replan and
solver policy, the scale profile, the repeat count and the environment. Every field is
required and no other field is accepted; nothing is defaulted. The output is the
``measure_workloads`` record unchanged plus ``input_file_sha256``, the digest of the
bytes that were read. An existing output file is never overwritten.

Exit 0 means the record was written, whatever its runs answered: a run without a plan
is recorded as ``EXPLICIT_FAILURE``. Exit 2 means no record was written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Sequence
from dataclasses import fields
from enum import StrEnum
from pathlib import Path
from typing import Any, TypeVar

from manufacturing_scheduler.cpsat import ProfileMode, SolverProfile
from manufacturing_scheduler.errors import SchedulerError
from manufacturing_scheduler.measurement import ScaleProfile
from manufacturing_scheduler.replanning import ReplanPolicy, TriggerClass
from manufacturing_scheduler.workload import WorkloadConfig, build_workload

from scheduler_evaluation.workload_run import measure_workloads

INPUT_SCHEMA_VERSION = "scheduler.workload-run-input.v1"
INPUT_FIELDS = (
    "schema_version",
    "workloads",
    "policy",
    "scale",
    "repeats",
    "environment",
)
_Member = TypeVar("_Member", bound=StrEnum)


class RunInputError(ValueError):
    """The input file is not a complete, well-formed run description."""


def _object(value: object, names: Sequence[str], where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RunInputError(f"{where} must be an object")
    missing = sorted(set(names) - value.keys())
    unknown = sorted(value.keys() - set(names))
    if missing or unknown:
        raise RunInputError(f"{where}: missing {missing}, unknown {unknown}")
    return value


def _fields(
    value: object,
    cls: type[ReplanPolicy] | type[SolverProfile] | type[WorkloadConfig],
    where: str,
) -> dict[str, Any]:
    return dict(_object(value, [f.name for f in fields(cls)], where))


def _member(cls: type[_Member], value: object, where: str) -> _Member:
    for member in cls:
        if value == member.value:
            return member
    raise RunInputError(f"{where} must be one of {[m.value for m in cls]}")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise RunInputError("duplicate field in the input")
    return found


def _constant(text: str) -> Any:
    raise RunInputError(f"{text} is not allowed in the input")


def _policy(value: object) -> ReplanPolicy:
    policy = _fields(value, ReplanPolicy, "policy")
    solver = _fields(policy["solver"], SolverProfile, "policy.solver")
    solver["mode"] = _member(ProfileMode, solver["mode"], "policy.solver.mode")
    accepted = policy["accepted"]
    if not isinstance(accepted, list):
        raise RunInputError("policy.accepted must be a list")
    members = [_member(TriggerClass, item, "policy.accepted") for item in accepted]
    if len(set(members)) != len(members):
        raise RunInputError("policy.accepted repeats a trigger")
    policy["accepted"] = frozenset(members)
    policy["solver"] = SolverProfile(**solver)
    return ReplanPolicy(**policy)


def run(data: bytes) -> dict[str, Any]:
    """Validate the input bytes, then build and measure the workloads they state."""
    stated = _object(
        json.loads(data, object_pairs_hook=_unique, parse_constant=_constant),
        INPUT_FIELDS,
        "input",
    )
    if stated["schema_version"] != INPUT_SCHEMA_VERSION:
        raise RunInputError(f"schema_version must be {INPUT_SCHEMA_VERSION}")
    if not isinstance(stated["workloads"], list) or not stated["workloads"]:
        raise RunInputError("workloads must be a non-empty list")
    workloads = []
    for index, item in enumerate(stated["workloads"]):
        where = f"workloads[{index}]"
        entry = _object(item, ("seed", "config"), where)
        config = _fields(entry["config"], WorkloadConfig, f"{where}.config")
        config["scale"] = _member(ScaleProfile, config["scale"], f"{where}.scale")
        workloads.append(build_workload(WorkloadConfig(**config), entry["seed"]))
    record = measure_workloads(
        tuple(workloads),
        _policy(stated["policy"]),
        scale=_member(ScaleProfile, stated["scale"], "scale"),
        repeats=stated["repeats"],
        environment=stated["environment"],
    )
    return {**record, "input_file_sha256": hashlib.sha256(data).hexdigest()}


def _create(path: Path, text: str) -> None:
    """Create ``path`` with ``text``; a failed write leaves no partial record."""
    stream = path.open("x", encoding="utf-8")
    try:
        with stream:
            stream.write(text)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m scheduler_evaluation.workload_cli",
        description="Write a RAW_UNACCEPTED measurement of synthetic workloads.",
    )
    parser.add_argument("input", type=Path, help="run description (JSON)")
    parser.add_argument("output", type=Path, help="record to create (JSON)")
    args = parser.parse_args(argv)
    try:
        # Settled before solving, so a long run is not lost to a bad destination.
        if args.output.exists() or args.output.is_symlink():
            raise RunInputError(f"output already exists: {args.output}")
        if not args.output.parent.is_dir():
            raise RunInputError(f"output directory is missing: {args.output.parent}")
        record = run(args.input.read_bytes())
        text = json.dumps(record, indent=2, sort_keys=True, allow_nan=False)
        _create(args.output, text + "\n")
    except (OSError, ValueError, RecursionError, SchedulerError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
