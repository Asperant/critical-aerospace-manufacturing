"""WP-PLAT-005: HardwareProfile and measurement-profile records (TEST-PLAT-005-001)."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from profiles import (  # noqa: E402
    check,
    compare_host,
    envelope_problems,
    load_records,
    override,
    slice_cgroup,
)

RECORDS = load_records()
HP = RECORDS["HP-AILAB-01"]
MP = RECORDS["MP-UI-STATE-VISIBILITY-01"]
BENCH = RECORDS["BENCH-PERF-UI"]


def observed() -> dict[str, Any]:
    return dict(HP["host"])


def test_committed_records_are_valid_and_accepted() -> None:
    assert check(RECORDS) == []
    assert HP["status"] == MP["status"] == "ACCEPTED"
    assert MP["hardware_profile"] == "HP-AILAB-01" and MP["requirements"] == [
        "NFR-PERF-005"
    ]
    assert HP["resource_envelope"]["memory_max_bytes"] == 16 * 1024**3
    assert (
        MP["network"]["kind"] == "LOOPBACK" and MP["workload"]["profile"] == "WP-NORMAL"
    )
    assert BENCH["status"] == "ACTIVE"
    assert BENCH["requirements"] == ["NFR-PERF-005"]
    assert BENCH["measurement_profile"] == MP["id"]
    assert BENCH["hardware_profile"] == HP["id"]
    assert BENCH["workload_profile"] == "WP-NORMAL"
    assert BENCH["sampling"] == {
        "warmup_samples": 100,
        "measured_samples": 100,
        "repetitions": 1,
        "maximum_wait_seconds": 1200,
        "percentile": 95,
        "percentile_method": "nearest-rank",
    }
    assert BENCH["measurement"]["threshold_ms"] == 3000


@pytest.mark.parametrize(
    ("mutate", "fragment"),
    [
        (
            lambda r: r["MP-UI-STATE-VISIBILITY-01"].update(
                hardware_profile="HP-OTHER-01"
            ),
            "is not a record",
        ),
        (lambda r: r["HP-AILAB-01"].update(status="PROPOSED"), "binds non-accepted"),
        (
            lambda r: r["HP-AILAB-01"].update(id="HP-RENAMED-01"),
            "differs from the file name",
        ),
        (
            lambda r: r["HP-AILAB-01"]["acceptance"].pop("decision"),
            "'decision' is a required property",
        ),
        (
            lambda r: r["HP-AILAB-01"]["acceptance"].update(accepted_on="13.12.2026"),
            "is not a 'date'",
        ),
        (
            lambda r: r["MP-UI-STATE-VISIBILITY-01"]["network"].update(kind="WAN"),
            "is not one of",
        ),
        (
            lambda r: r["MP-UI-STATE-VISIBILITY-01"].update(requirements=[]),
            "should be non-empty",
        ),
        (
            lambda r: r["BENCH-PERF-UI"].update(measurement_profile="MP-OTHER-01"),
            "is not a record",
        ),
        (
            lambda r: r["MP-UI-STATE-VISIBILITY-01"]["workload"].update(
                profile="WP-FIXTURE"
            ),
            "is not one of",
        ),
        (lambda r: r["HP-AILAB-01"].update(extra=True), "Additional properties"),
        (
            lambda r: r["HP-AILAB-01"].update(schema="cap.hardware-profile/v9"),
            "unknown schema",
        ),
    ],
)
def test_invalid_records_are_reported(mutate: Any, fragment: str) -> None:
    records = copy.deepcopy(RECORDS)
    mutate(records)
    assert any(fragment in problem for problem in check(records)), check(records)


def test_same_host_matches_with_memory_tolerance() -> None:
    host = observed()
    host["memory_bytes"] = int(host["memory_bytes"] * 0.995)
    assert compare_host(HP, host) == ([], [])


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("cpu_model", "AMD EPYC 7763"),
        ("logical_cpus", 16),
        ("threads_per_core", 2),
        ("memory_bytes", 16 * 1024**3),
        ("gpu", None),
    ],
)
def test_other_hardware_is_not_this_profile(field: str, value: Any) -> None:
    host = observed()
    host[field] = value
    mismatches, _ = compare_host(HP, host)
    assert len(mismatches) == 1 and field in mismatches[0]


def test_software_drift_is_reported_not_failed() -> None:
    host = observed()
    host["kernel"] = "7.1.0-1-generic"
    host["container_runtime"] = "Docker Engine 30.0.0 (systemd cgroup driver)"
    mismatches, drift = compare_host(HP, host)
    assert mismatches == [] and len(drift) == 2


def _slice(tmp_path: Path, value: str | None) -> Path:
    if value is not None:
        directory = tmp_path / slice_cgroup(HP["resource_envelope"]["slice"])
        directory.mkdir(parents=True)
        (directory / "memory.max").write_text(value + "\n", encoding="utf-8")
    return tmp_path


def test_slice_path_follows_systemd_nesting() -> None:
    assert slice_cgroup("cap-eval-16g.slice") == Path(
        "cap.slice/cap-eval.slice/cap-eval-16g.slice"
    )
    assert slice_cgroup("plain.slice") == Path("plain.slice")


def test_envelope_must_be_active_with_the_exact_limit(tmp_path: Path) -> None:
    assert "not active" in envelope_problems(HP, tmp_path)[0]
    assert envelope_problems(HP, _slice(tmp_path, str(16 * 1024**3))) == []


@pytest.mark.parametrize("value", ["max", str(32 * 1024**3), str(8 * 1024**3)])
def test_envelope_with_a_different_limit_fails(tmp_path: Path, value: str) -> None:
    problems = envelope_problems(HP, _slice(tmp_path, value))
    assert len(problems) == 1 and "requires" in problems[0]


def test_override_puts_every_service_in_the_slice() -> None:
    body = json.loads(override(HP, ["demo-core", "demo-twin"]))
    assert body == {
        "services": {
            "demo-core": {"cgroup_parent": "cap-eval-16g.slice"},
            "demo-twin": {"cgroup_parent": "cap-eval-16g.slice"},
        }
    }
    with pytest.raises(ValueError):
        override(HP, [])


def _preflight(
    storage_low: list[str], envelope: list[str], observed: dict[str, Any] | None = None
) -> tuple[list[str], list[str]]:
    from profiles import preflight

    record = RECORDS["HP-AILAB-01"]
    host = observed if observed is not None else dict(record["host"])
    return preflight(
        record,
        [],
        observed=host,
        envelope=lambda r: envelope,
        storage=lambda paths: ({"/": 0.85 if not storage_low else 0.1}, storage_low),
    )


def test_benchmark_preflight_passes_only_with_host_envelope_and_headroom() -> None:
    problems, lines = _preflight([], [])
    assert problems == [] and "storage /: 85.0% free" in lines


def test_benchmark_preflight_fails_on_low_disk_headroom() -> None:
    problems, _ = _preflight(
        ["/: 10.0% free, below the required 20% (NFR-RES-004)"], []
    )
    assert problems == ["storage: /: 10.0% free, below the required 20% (NFR-RES-004)"]


def test_benchmark_preflight_fails_without_envelope_or_on_other_hardware() -> None:
    problems, _ = _preflight(
        [],
        ["slice not active"],
        observed={**RECORDS["HP-AILAB-01"]["host"], "cpu_model": "other"},
    )
    assert any(p.startswith("host: cpu_model") for p in problems)
    assert "envelope: slice not active" in problems


def test_benchmark_preflight_reads_the_retention_policy_ratio() -> None:
    from profiles import _storage_headroom

    ratios, _ = _storage_headroom([])
    assert ratios and all(0.0 <= r <= 1.0 for r in ratios.values())
