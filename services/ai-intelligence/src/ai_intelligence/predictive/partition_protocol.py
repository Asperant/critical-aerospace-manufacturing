"""Versioned research partition semantics shared by predictive model families."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CalibrationBinding:
    split_version: str
    partition: str
    protocol_version: str
    assignment_sha256: str
    group_count: int


def split_protocol_version(split_version: str) -> str:
    if split_version == "1" or split_version == "v1" or split_version.endswith("-v1"):
        return "1"
    if split_version == "2" or split_version == "v2" or split_version.endswith("-v2"):
        return "2"
    raise ValueError(f"unsupported split version for calibration: {split_version}")


def calibration_binding(
    split_version: str, assignments: Mapping[str, object]
) -> CalibrationBinding:
    """Resolve calibration only through explicit version semantics.

    v1 is the historical CHG-090 exception: VALIDATION is the physical
    calibration partition and is not an unbiased validation estimate. v2 has
    distinct VALIDATION and CAL roles. Unknown versions fail closed.
    """
    protocol = split_protocol_version(split_version)
    if protocol == "1":
        partition = "VALIDATION"
        protocol = "legacy-validation-calibration-v1"
    elif protocol == "2":
        partition = "CAL"
        protocol = "disjoint-calibration-v2"
    else:
        raise ValueError(f"unsupported split version for calibration: {split_version}")
    groups = sorted(
        key
        for key, value in assignments.items()
        if getattr(value, "value", value) == partition
    )
    if not groups:
        raise ValueError(
            f"SplitManifest v{split_version} requires a populated {partition} partition"
        )
    digest = hashlib.sha256(
        json.dumps(groups, separators=(",", ":")).encode()
    ).hexdigest()
    return CalibrationBinding(split_version, partition, protocol, digest, len(groups))
