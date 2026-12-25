"""WP-PLAT-004: ResourceProfile budget and cgroup footprint harness."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from footprint import (  # noqa: E402
    Container,
    Reading,
    budget,
    compose_services,
    discover,
    limit_bytes,
    measure,
    nearest_rank,
    read,
    summarize,
    verdicts,
)
from profiles import check, load_records  # noqa: E402

RECORDS = load_records()
RP = RECORDS["RP-FULL-16G"]
G = 1024**3
BOUND = {
    "workload_profile": "WP-NORMAL",
    "host_check": "MATCH",
    "envelope_active": True,
    "containers_in_envelope": True,
    "release_id": "REL-1",
}


def test_committed_resource_profile_is_valid_and_within_envelope() -> None:
    assert check(RECORDS) == []
    assert RP["bounds"]["steady_p95_memory_bytes"] == 12 * G
    assert RP["bounds"]["peak_memory_bytes"] == 14 * G
    assert RP["bounds"]["steady_window_seconds"] == 1800
    assert RP["bounds"]["soak_window_seconds"] == 8 * 3600


def test_full_profile_limits_fit_the_peak_bound() -> None:
    report = budget(RP, compose_services())
    assert report["problems"] == []
    assert report["total_limit_bytes"] <= 14 * G
    assert report["services"] == sum(len(v) for v in RP["service_classes"].values())


@pytest.mark.parametrize(
    ("mutate", "fragment"),
    [
        (
            lambda s: s["postgres"]["deploy"]["resources"]["limits"].update(
                memory="9g"
            ),
            "exceeds the peak bound",
        ),
        (
            lambda s: s["nats"]["deploy"]["resources"]["limits"].pop("memory"),
            "nats: no usable memory limit",
        ),
        (
            lambda s: s.update(
                extra={
                    "profiles": ["full"],
                    "restart": "no",
                    "deploy": {"resources": {"limits": {"memory": "1m"}}},
                }
            ),
            "extra: must belong to exactly one service class",
        ),
        (lambda s: s.pop("demo-ui"), "demo-ui: classified but not in Compose profile"),
    ],
)
def test_budget_violations_are_reported(mutate: Any, fragment: str) -> None:
    services = copy.deepcopy(compose_services())
    mutate(services)
    assert any(fragment in p for p in budget(RP, services)["problems"])


def test_resource_profile_bounds_are_checked() -> None:
    records = copy.deepcopy(RECORDS)
    records["RP-FULL-16G"]["bounds"]["peak_memory_bytes"] = 20 * G
    assert any("exceeds the hardware envelope" in p for p in check(records))
    records["RP-FULL-16G"]["bounds"]["steady_p95_memory_bytes"] = 30 * G
    assert any("steady bound exceeds the peak bound" in p for p in check(records))


def test_limit_parsing() -> None:
    assert limit_bytes("512m") == 512 * 1024**2 and limit_bytes("1g") == G
    with pytest.raises(ValueError):
        limit_bytes("1.5g")


def test_nearest_rank_percentile() -> None:
    values = list(range(1, 101))
    assert nearest_rank(values, 95) == 95 and nearest_rank(values, 50) == 50
    assert nearest_rank([7.0], 95) == 7.0


def _samples(
    memory: list[int], cpu_step: int = 2_000_000, oom_end: int = 0
) -> list[tuple[float, dict[str, Reading]]]:
    out = []
    for i, m in enumerate(memory):
        oom = oom_end if i == len(memory) - 1 else 0
        out.append(
            (
                float(i),
                {"a": Reading(m, i * cpu_step, oom), "b": Reading(G, i * cpu_step, 0)},
            )
        )
    return out


def test_summary_combines_containers_and_counts_oom() -> None:
    stats = summarize(_samples([G, 2 * G, 3 * G], oom_end=1), logical_cpus=4)
    assert (
        stats["memory_bytes"]["max"] == 4 * G and stats["memory_bytes"]["p50"] == 3 * G
    )
    assert stats["cpu_cores"]["mean"] == 4.0  # 2 containers x 2 s CPU per 1 s
    assert stats["cpu_cores"]["saturated_fraction"] == 1.0
    assert stats["oom_kills"] == {"a": 1} and stats["oom_kills_total"] == 1


def test_vanished_container_is_reported_and_blocks_a_verdict() -> None:
    samples = _samples([G, G, G])
    del samples[-1][1]["b"]
    stats = summarize(samples, logical_cpus=8)
    assert stats["vanished_containers"] == ["b"]
    result = verdicts(stats, RP, BOUND)
    assert result["NFR-RES-002"]["verdict"] == "NOT_JUDGED"
    assert "container set changed" in result["NFR-RES-002"]["reason"]


def _stats(p95: float, peak: float, oom: int, window: float) -> dict[str, Any]:
    return {
        "memory_bytes": {"p95": p95, "max": peak},
        "oom_kills_total": oom,
        "window_seconds": window,
        "vanished_containers": [],
        "appeared_containers": [],
    }


def test_verdicts_need_window_and_context() -> None:
    soak = verdicts(_stats(10 * G, 13 * G, 0, 8 * 3600), RP, BOUND)
    assert {k: v["verdict"] for k, v in soak.items()} == {
        "NFR-RES-001": "PASS",
        "NFR-RES-002": "PASS",
        "NFR-RES-003": "PASS",
        "NFR-RES-008": "CHARACTERIZED",
    }
    short = verdicts(_stats(10 * G, 13 * G, 0, 600), RP, BOUND)
    assert (
        short["NFR-RES-001"]["verdict"] == "NOT_JUDGED"
        and "600s < 1800s" in short["NFR-RES-001"]["reason"]
    )
    assert short["NFR-RES-002"]["verdict"] == "PASS"
    unbound = verdicts(
        _stats(10 * G, 13 * G, 0, 8 * 3600),
        RP,
        {**BOUND, "workload_profile": None, "containers_in_envelope": False},
    )
    reason = unbound["NFR-RES-001"]["reason"]
    assert "no WorkloadProfile bound" in reason and "envelope slice" in reason


def test_exceeding_a_bound_is_a_failure_not_a_raise() -> None:
    result = verdicts(_stats(13 * G, 15 * G, 1, 8 * 3600), RP, BOUND)
    assert result["NFR-RES-001"]["verdict"] == "FAIL"
    assert result["NFR-RES-002"]["verdict"] == "FAIL"
    assert result["NFR-RES-003"]["verdict"] == "FAIL"
    unjudged = verdicts(_stats(13 * G, 10 * G, 0, 60), RP, BOUND)
    assert unjudged["NFR-RES-001"] == {
        "verdict": "NOT_JUDGED",
        "observed": "FAIL",
        "reason": "window 60s < 1800s",
        "requirement": "p95 combined memory <= steady bound",
    }


def _cgroup(path: Path, memory: int, cpu: int, oom: int) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "memory.current").write_text(f"{memory}\n")
    (path / "cpu.stat").write_text(f"usage_usec {cpu}\nuser_usec 1\n")
    (path / "memory.events").write_text(f"low 0\noom 2\noom_kill {oom}\n")


def test_discover_and_read_cgroup_v2(tmp_path: Path) -> None:
    proc, root = tmp_path / "proc", tmp_path / "cg"
    (proc / "42").mkdir(parents=True)
    (proc / "42" / "cgroup").write_text("0::/cap-eval-16g.slice/docker-abc.scope\n")
    _cgroup(root / "cap-eval-16g.slice" / "docker-abc.scope", 1000, 5, 1)

    def docker(args: Any) -> str:
        if args[0] == "ps":
            assert "label=com.docker.compose.project=cap-platform" in args
            return "abc\n"
        return json.dumps([{"Name": "/cap-platform-postgres-1", "State": {"Pid": 42}}])

    (container,) = discover("cap-platform", docker, proc, root)
    assert container.name == "cap-platform-postgres-1"
    assert "cap-eval-16g.slice" in container.cgroup.parts
    assert read(container) == Reading(1000, 5, 1)


def test_measure_samples_until_duration_and_skips_gone_cgroups(tmp_path: Path) -> None:
    ticks = iter([0.0, 0.0, 5.0, 10.0])
    present = Container("a", tmp_path / "a")
    gone = Container("b", tmp_path / "b")
    _cgroup(present.cgroup, 10, 1, 0)
    samples = measure(
        [present, gone],
        duration=10,
        interval=5,
        warmup=0,
        clock=lambda: next(ticks),
        sleep=lambda s: None,
    )
    assert [t for t, _ in samples] == [0.0, 5.0, 10.0]
    assert all(set(r) == {"a"} for _, r in samples)
