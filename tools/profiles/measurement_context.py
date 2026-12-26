#!/usr/bin/env python3
"""WP-PERF-001: measurement-context binding check for every quantitative NFR.

NFR-GOV-004/005/006 (01 Item 82 "Measurement Context"): every quantitative NFR
names its metric and measurement context; a hardware-dependent result names a
HardwareProfile; a load-dependent result names a WorkloadProfile or an
equivalent workload definition.

The quantitative NFRs are the registry nodes with a ``measurement`` block
(traceability/trace_edges.yaml, seeded from 03 §17; no second copy is kept).
Each is resolved against the records in ``records/``:

* hardware: ``N/A ...`` -> NOT_HARDWARE_BOUND; an accepted alias below ->
  that cap.hardware-profile/v1 record (must be ACCEPTED); ``HP: ...`` or
  ``(recorded)`` text -> RECORDED_WITH_RUN (the run must carry the profile);
  anything else is a finding.
* workload: ``—`` -> NOT_LOAD_BOUND; canonical ``WP-*``/``SP-*`` names ->
  those cap.workload-profile/v1 records (must exist); any other text ->
  EQUIVALENT_DEFINITION (the BenchmarkDefinition carries it and the run
  records its counts).
* every cap.benchmark-definition/v1 record must be a VERIFIED_BY asset of each
  NFR it lists and agree with that NFR's resolved hardware/workload.

    measurement_context.py [--registry PATH] [--out FILE]

Exit 0 without findings, 1 with findings, 2 when inputs are unreadable.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from profiles import load_records  # noqa: E402

REGISTRY = ROOT / "traceability" / "trace_edges.yaml"
SCHEMA = "cap.measurement-context-report/v1"
PROTOCOL = "MPROT-CAP-01"
# 03 §17 spellings of an accepted HardwareProfile record.
HARDWARE_ALIASES = {"accepted 16 GiB shared Linux host": "HP-AILAB-01"}
# Workload-profile shaped names (WP-NORMAL, SP-STRESS, ...), not WP IDs (WP-OBS-005).
WORKLOAD_ID = re.compile(r"\b(?:WP|SP)-[A-Z]+(?:-[A-Z]+)*\b(?!-?[0-9])")
NO_WORKLOAD = {"—", "-", ""}


class Unreadable(RuntimeError):
    pass


def load_registry(path: Path) -> tuple[dict[str, Any], dict[str, list[str]]]:
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise Unreadable(f"{path}: {error}") from error
    if not isinstance(document, dict):
        raise Unreadable(f"{path}: not a mapping")
    registry = cast(dict[str, Any], document)
    verified: dict[str, list[str]] = {}
    for edge in cast(list[dict[str, str]], registry.get("edges") or []):
        if edge.get("relation") == "VERIFIED_BY":
            verified.setdefault(edge["from"], []).append(edge["to"])
    return cast(dict[str, Any], registry.get("requirements") or {}), verified


def _hardware(text: str, records: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    if text.startswith("N/A"):
        return {"class": "NOT_HARDWARE_BOUND"}
    for alias, profile in HARDWARE_ALIASES.items():
        if alias in text:
            record = records.get(profile)
            problem = None
            if record is None or record.get("schema") != "cap.hardware-profile/v1":
                problem = f"hardware profile {profile} is not a record"
            elif record.get("status") != "ACCEPTED":
                problem = f"hardware profile {profile} is not ACCEPTED"
            return {"class": "PROFILE", "profile": profile, "problem": problem}
    if text.startswith("HP:") or "recorded)" in text:
        return {"class": "RECORDED_WITH_RUN"}
    return {"class": "UNRESOLVED", "problem": f"hardware context {text!r} unresolved"}


def _workload(text: str, records: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    if text.strip() in NO_WORKLOAD:
        return {"class": "NOT_LOAD_BOUND"}
    names = sorted(set(WORKLOAD_ID.findall(text)))
    if not names:
        return {"class": "EQUIVALENT_DEFINITION"}
    missing = [
        n
        for n in names
        if records.get(n, {}).get("schema") != "cap.workload-profile/v1"
        or records[n].get("status") != "CANONICAL"
    ]
    problem = (
        f"workload profile(s) {missing} are not canonical records" if missing else None
    )
    return {"class": "PROFILE", "profiles": names, "problem": problem}


def build(
    requirements: Mapping[str, Any],
    verified: Mapping[str, Sequence[str]],
    records: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    findings: list[str] = []
    definitions = {
        name: r
        for name, r in records.items()
        if r.get("schema") == "cap.benchmark-definition/v1"
    }
    for nfr, node in sorted(requirements.items()):
        measurement = node.get("measurement") if isinstance(node, dict) else None
        if not isinstance(measurement, dict):
            continue
        m = cast(dict[str, Any], measurement)
        metric = str(m.get("metric") or "").strip()
        threshold = str(m.get("threshold") or "").strip()
        assets = sorted(verified.get(nfr, []))
        hardware = _hardware(str(m.get("hardware") or "").strip(), records)
        workload = _workload(str(m.get("workload") or ""), records)
        benchmarks = [a for a in assets if a.startswith("BENCH-")]
        row = {
            "nfr": nfr,
            "class": cast(dict[str, Any], node.get("meta") or {}).get("class"),
            "metric": metric,
            "threshold": threshold,
            "verified_by": assets,
            "benchmarks": benchmarks,
            "benchmark_definitions": [b for b in benchmarks if b in definitions],
            "hardware": {k: v for k, v in hardware.items() if k != "problem"},
            "workload": {k: v for k, v in workload.items() if k != "problem"},
        }
        rows.append(row)
        if not metric:
            findings.append(f"{nfr}: no metric (NFR-GOV-004)")
        if not threshold:
            findings.append(f"{nfr}: no threshold/characterization (NFR-GOV-004)")
        if not assets:
            findings.append(f"{nfr}: no VERIFIED_BY asset (NFR-GOV-004)")
        if hardware.get("problem"):
            findings.append(f"{nfr}: {hardware['problem']} (NFR-GOV-005)")
        if workload.get("problem"):
            findings.append(f"{nfr}: {workload['problem']} (NFR-GOV-006)")
    by_nfr = {row["nfr"]: row for row in rows}
    for name, definition in sorted(definitions.items()):
        for nfr in definition.get("requirements", []):
            row = by_nfr.get(nfr)
            if row is None:
                findings.append(f"{name}: {nfr} is not a quantitative NFR")
                continue
            if name not in row["benchmarks"]:
                findings.append(f"{name}: not a VERIFIED_BY asset of {nfr}")
            hw = row["hardware"]
            if (
                hw["class"] == "PROFILE"
                and definition.get("hardware_profile") != hw["profile"]
            ):
                findings.append(
                    f"{name}: hardware {definition.get('hardware_profile')} "
                    f"differs from {nfr}'s {hw['profile']}"
                )
            wl = row["workload"]
            if (
                wl["class"] == "PROFILE"
                and definition.get("workload_profile") not in wl["profiles"]
            ):
                findings.append(
                    f"{name}: workload {definition.get('workload_profile')} "
                    f"is not {nfr}'s {wl['profiles']}"
                )
    protocol = records.get(PROTOCOL)
    if protocol is None or protocol.get("status") != "CANONICAL":
        findings.append(
            f"{PROTOCOL}: measurement protocol record missing or not CANONICAL"
        )
    return {
        "schema": SCHEMA,
        "protocol": PROTOCOL,
        "quantitative_nfrs": len(rows),
        "hardware_classes": dict(
            sorted(Counter(r["hardware"]["class"] for r in rows).items())
        ),
        "workload_classes": dict(
            sorted(Counter(r["workload"]["class"] for r in rows).items())
        ),
        "nfrs_with_benchmark_definition": sum(
            bool(r["benchmark_definitions"]) for r in rows
        ),
        "workload_profiles": sorted(
            n
            for n, r in records.items()
            if r.get("schema") == "cap.workload-profile/v1"
        ),
        "findings": findings,
        "result": "PASS" if not findings else "FAIL",
        "rows": rows,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--registry", type=Path, default=REGISTRY)
    parser.add_argument("--out", type=Path, help="write the JSON report here")
    args = parser.parse_args(argv)
    try:
        requirements, verified = load_registry(args.registry)
    except Unreadable as error:
        print(f"measurement-context: UNREADABLE {error}", file=sys.stderr)
        return 2
    report = build(requirements, verified, load_records())
    if args.out:
        args.out.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", "utf-8"
        )
    for finding in report["findings"]:
        print(f"FINDING {finding}")
    print(
        f"measurement-context: {report['quantitative_nfrs']} quantitative NFR(s), "
        f"hardware {report['hardware_classes']}, workload {report['workload_classes']}, "
        f"{len(report['findings'])} finding(s)"
    )
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
