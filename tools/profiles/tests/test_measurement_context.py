"""WP-PERF-001: workload profiles, measurement protocol and NFR context binding."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from measurement_context import build, load_registry, main  # noqa: E402
from profiles import check, load_records  # noqa: E402

RECORDS = load_records()


def _node(workload: str, hardware: str, metric: str = "latency") -> dict[str, Any]:
    return {
        "meta": {"class": "S2"},
        "measurement": {
            "metric": metric,
            "threshold": "p95 ≤ 1 s",
            "workload": workload,
            "hardware": hardware,
            "observed": None,
        },
    }


HP_TEXT = "HP: accepted 16 GiB shared Linux host (EVALUATION HardwareProfile)"


def test_canonical_workload_profiles_match_01_item_82() -> None:
    assert check(RECORDS) == []
    compositions = {
        name: r["composition"]
        for name, r in RECORDS.items()
        if r["schema"] == "cap.workload-profile/v1"
    }
    assert compositions == {
        "WP-SMALL": {"tools": 25, "active_lots": 200, "approximate": True},
        "WP-NORMAL": {"tools": 100, "active_lots": 1000, "approximate": True},
        "WP-STRESS": {"tools": 200, "active_lots": 2000, "approximate": True},
        "SP-NORMAL": {
            "eligible_lots_max": 100,
            "relevant_tools_max": 50,
            "approximate": True,
        },
        "SP-STRESS": {
            "eligible_lots_max": 250,
            "relevant_tools_max": 100,
            "approximate": True,
        },
    }
    protocol = RECORDS["MPROT-CAP-01"]
    assert protocol["sampling"]["formal_latency_min_observations"] >= 100
    assert protocol["sampling"]["single_fastest_run"] == "PROHIBITED"
    assert protocol["clock"]["wall_clock"] == "monotonic elapsed time"
    assert protocol["reporting"]["percentiles"] == [50, 95, 99]
    assert {"HardwareProfile", "WorkloadProfile", "BenchmarkDefinition"} <= set(
        protocol["context_binding"]
    )


@pytest.mark.parametrize(
    ("record", "mutate", "fragment"),
    [
        ("WP-NORMAL", lambda r: r["composition"].pop("active_lots"), "active_lots"),
        ("SP-STRESS", lambda r: r.update(id="WP-STRESS2"), "WP-STRESS2"),
        (
            "MPROT-CAP-01",
            lambda r: r["sampling"].update(formal_latency_min_observations=20),
            "100",
        ),
        (
            "MPROT-CAP-01",
            lambda r: r["sampling"].update(single_fastest_run="ALLOWED"),
            "PROHIBITED",
        ),
        ("BENCH-PERF-UI", lambda r: r.update(workload_profile="WP-HUGE"), "WP-NORMAL"),
    ],
)
def test_invalid_profile_records_are_rejected(
    record: str, mutate: Any, fragment: str
) -> None:
    records = copy.deepcopy(RECORDS)
    mutate(records[record])
    assert any(fragment in problem for problem in check(records))


def test_benchmark_requires_a_canonical_workload_record() -> None:
    records = copy.deepcopy(RECORDS)
    records["WP-NORMAL"]["status"] = "RETIRED"
    assert any("canonical workload" in p for p in check(records))
    del records["WP-NORMAL"]
    assert any("is not a record" in p for p in check(records))


def test_committed_registry_binds_every_quantitative_nfr() -> None:
    requirements, verified = load_registry(
        Path(__file__).resolve().parents[3] / "traceability/trace_edges.yaml"
    )
    report = build(requirements, verified, RECORDS)
    assert report["findings"] == [] and report["result"] == "PASS"
    assert report["quantitative_nfrs"] >= 100
    rows = {r["nfr"]: r for r in report["rows"]}
    ui = rows["NFR-PERF-005"]
    assert ui["hardware"] == {"class": "PROFILE", "profile": "HP-AILAB-01"}
    assert ui["workload"] == {"class": "PROFILE", "profiles": ["WP-NORMAL"]}
    assert ui["benchmark_definitions"] == ["BENCH-PERF-UI"]
    assert rows["NFR-GOV-004"]["workload"]["class"] == "NOT_LOAD_BOUND"
    assert rows["NFR-GOV-004"]["hardware"]["class"] == "NOT_HARDWARE_BOUND"


@pytest.mark.parametrize(
    ("node", "assets", "fragment"),
    [
        (
            _node("WP-NORMAL", HP_TEXT, metric=""),
            ["BENCH-X"],
            "no metric (NFR-GOV-004)",
        ),
        (_node("WP-NORMAL", HP_TEXT), [], "no VERIFIED_BY asset (NFR-GOV-004)"),
        (_node("WP-NORMAL", "somewhere fast"), ["BENCH-X"], "unresolved (NFR-GOV-005)"),
        (
            _node("WP-HUGE load", HP_TEXT),
            ["BENCH-X"],
            "['WP-HUGE'] are not canonical records (NFR-GOV-006)",
        ),
    ],
)
def test_missing_or_unknown_context_is_a_finding(
    node: dict[str, Any], assets: list[str], fragment: str
) -> None:
    report = build({"NFR-TEST-001": node}, {"NFR-TEST-001": assets}, RECORDS)
    assert any(fragment in f for f in report["findings"]), report["findings"]
    assert report["result"] == "FAIL"


def test_work_package_ids_are_not_mistaken_for_workloads() -> None:
    report = build(
        {
            "NFR-TEST-001": _node(
                "as defined by WP-OBS-005 runs", "N/A (not hardware-bound)"
            )
        },
        {"NFR-TEST-001": ["TEST-X"]},
        RECORDS,
    )
    assert not any("NFR-TEST-001" in f for f in report["findings"])
    assert report["rows"][0]["workload"]["class"] == "EQUIVALENT_DEFINITION"


def test_benchmark_definition_must_agree_with_its_nfr() -> None:
    records = copy.deepcopy(RECORDS)
    requirements = {"NFR-PERF-005": _node("WP-STRESS", HP_TEXT)}
    report = build(requirements, {"NFR-PERF-005": ["BENCH-PERF-UI"]}, records)
    assert any(
        "workload WP-NORMAL is not NFR-PERF-005's ['WP-STRESS']" in f
        for f in report["findings"]
    )
    report = build(
        {"NFR-PERF-005": _node("WP-NORMAL", HP_TEXT)},
        {"NFR-PERF-005": ["BENCH-OTHER"]},
        records,
    )
    assert any(
        "BENCH-PERF-UI: not a VERIFIED_BY asset of NFR-PERF-005" in f
        for f in report["findings"]
    )
    report = build({}, {}, records)
    assert any(
        "NFR-PERF-005 is not a quantitative NFR" in f for f in report["findings"]
    )


def test_hardware_alias_requires_an_accepted_record() -> None:
    records = copy.deepcopy(RECORDS)
    records["HP-AILAB-01"]["status"] = "PROPOSED"
    report = build(
        {"NFR-TEST-001": _node("—", HP_TEXT)}, {"NFR-TEST-001": ["BENCH-X"]}, records
    )
    assert any(
        "HP-AILAB-01 is not ACCEPTED (NFR-GOV-005)" in f for f in report["findings"]
    )


def test_cli_writes_report_and_fails_closed_on_unreadable_registry(
    tmp_path: Path,
) -> None:
    out = tmp_path / "report.json"
    assert main(["--out", str(out)]) == 0
    assert (
        json.loads(out.read_text(encoding="utf-8"))["schema"]
        == "cap.measurement-context-report/v1"
    )
    bad = tmp_path / "bad.yaml"
    bad.write_text("requirements: [unclosed", encoding="utf-8")
    assert main(["--registry", str(bad)]) == 2
