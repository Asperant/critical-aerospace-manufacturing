"""WP-OBJ-002: retention/quota policy enforcement (INSP-RES-RETENTION, INSP-OBS-RETENTION, NFR-RES-004)."""

from __future__ import annotations

import copy
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[2] / "packages/artifacts/src"))

import retention  # noqa: E402
from retention import (  # noqa: E402
    ROOT,
    Unavailable,
    Usage,
    definition_problems,
    headroom,
    host_problems,
    load_policy,
    measure,
    mount_point,
    parse_size,
    policy_problems,
    upload_problems,
    volume_sizes,
)

POLICY = load_policy(ROOT)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A copy of the files the check reads, to break one at a time."""
    for relative in [
        "infra/retention/policy.json",
        "infra/compose/compose.yaml",
        "infra/observability/compose.yaml",
        "infra/compose/stack.sh",
        *[
            p.relative_to(ROOT).as_posix()
            for p in (ROOT / ".github/workflows").glob("*.yml")
        ],
    ]:
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / relative, tmp_path / relative)
    return tmp_path


def edit_yaml(root: Path, relative: str, change: Any) -> None:
    path = root / relative
    data = yaml.safe_load(path.read_text())
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def test_repository_definitions_enforce_the_policy() -> None:
    assert policy_problems(POLICY) == []
    assert definition_problems(ROOT, POLICY) == []


def test_policy_matches_the_artifact_expiry_default() -> None:
    from cap_artifacts.retention import DEFAULT_DAYS, EXPIRING_CLASS

    ephemeral = retention.classes(POLICY)["artifacts-ephemeral"]
    assert ephemeral["limit"]["days"] == DEFAULT_DAYS
    assert ephemeral["store"]["bucket"].endswith(EXPIRING_CLASS.lower())


def test_telemetry_keeps_at_least_seven_days() -> None:
    limit = retention.classes(POLICY)["telemetry"]["limit"]
    assert limit["days"] >= 7 and limit["min_days"] == 7


@pytest.mark.parametrize(
    ("mutate", "problem"),
    [
        (lambda p: p["classes"][0].pop("limit"), "lacks limit"),
        (lambda p: p["classes"].append(copy.deepcopy(p["classes"][0])), "not unique"),
        (lambda p: p["classes"][0].update(kind="FOREVER"), "kind must be one of"),
        (
            lambda p: retention.classes(p)["telemetry"]["limit"].update(days=6),
            "at least 7 days",
        ),
        (lambda p: p["headroom"].update(min_free_ratio=0.1), "at least 0.20"),
        (lambda p: retention.classes(p)["broker"].update(limit={}), "has no limit"),
        (
            lambda p: retention.classes(p)["audit-records"].update(
                kind="EXPIRE", limit={"days": 30}
            ),
            "audit records must be RETAINED",
        ),
        (
            lambda p: retention.classes(p)["audit-records"]["store"].update(
                service="openobserve"
            ),
            "audit records must be RETAINED",
        ),
        (
            lambda p: p["classes"].remove(retention.classes(p)["audit-records"]),
            "audit records must be RETAINED",
        ),
    ],
)
def test_broken_policy_is_refused(mutate: Any, problem: str) -> None:
    policy = copy.deepcopy(POLICY)
    mutate(policy)
    assert any(problem in p for p in policy_problems(policy))


def _drop_logging(data: dict[str, Any]) -> None:
    data["services"]["postgres"].pop("logging")


def _grow_logs(data: dict[str, Any]) -> None:
    data["services"]["demo-core"]["logging"] = {
        "driver": "json-file",
        "options": {"max-size": "1g", "max-file": "3"},
    }


def _new_volume(data: dict[str, Any]) -> None:
    data["volumes"]["scratch-data"] = None


def _o2_retention(data: dict[str, Any]) -> None:
    data["services"]["openobserve"]["environment"].pop("ZO_COMPACT_DATA_RETENTION_DAYS")


def _nats_flags(data: dict[str, Any]) -> None:
    data["services"]["nats"]["command"] = ["-js", "-sd", "/data"]


def _nats_max_age(data: dict[str, Any]) -> None:
    data["configs"]["nats-server-conf"]["content"] += "max_age: 24h\n"


def _nats_store(data: dict[str, Any]) -> None:
    data["configs"]["nats-server-conf"]["content"] = data["configs"][
        "nats-server-conf"
    ]["content"].replace("1G", "100G")


def _valkey(data: dict[str, Any]) -> None:
    data["services"]["valkey"]["command"] = ["valkey-server", "--appendonly", "yes"]


def _temporal(data: dict[str, Any]) -> None:
    data["services"]["temporal-namespace"]["command"] = [
        c.replace(" --retention 168h", "")
        for c in data["services"]["temporal-namespace"]["command"]
    ]


def _seaweed(data: dict[str, Any]) -> None:
    data["services"]["seaweedfs"]["command"] = ["server", "-dir=/data", "-s3"]


@pytest.mark.parametrize(
    ("relative", "change", "problem"),
    [
        (
            "infra/compose/compose.yaml",
            _drop_logging,
            "service postgres has no bounded json-file logging",
        ),
        (
            "infra/compose/compose.yaml",
            _grow_logs,
            "service demo-core has no bounded json-file logging",
        ),
        (
            "infra/compose/compose.yaml",
            _new_volume,
            "named volume scratch-data is not classified",
        ),
        (
            "infra/observability/compose.yaml",
            _o2_retention,
            "ZO_COMPACT_DATA_RETENTION_DAYS is None",
        ),
        (
            "infra/compose/compose.yaml",
            _nats_flags,
            "nats: must start from the bounded configuration",
        ),
        ("infra/compose/compose.yaml", _nats_max_age, "would expire published facts"),
        ("infra/compose/compose.yaml", _nats_store, "max_file_store must be 1G"),
        ("infra/compose/compose.yaml", _valkey, "valkey:"),
        ("infra/compose/compose.yaml", _seaweed, "seaweedfs:"),
        (
            "infra/compose/compose.yaml",
            _temporal,
            "temporal-namespace: namespace create must set --retention 168h",
        ),
    ],
)
def test_definition_drift_is_detected(
    tree: Path, relative: str, change: Any, problem: str
) -> None:
    edit_yaml(tree, relative, change)
    problems = definition_problems(tree, POLICY)
    assert any(problem in p for p in problems), problems


def test_unclassified_bucket_is_detected(tree: Path) -> None:
    stack = tree / "infra/compose/stack.sh"
    stack.write_text(
        stack.read_text().replace(
            "cap-artifacts-rc-d)", "cap-artifacts-rc-d cap-artifacts-rc-x)"
        )
    )
    assert any(
        "cap-artifacts-rc-x is not classified" in p
        for p in definition_problems(tree, POLICY)
    )


@pytest.mark.parametrize(
    ("days", "ok"),
    [(None, False), (0, False), (91, False), ("x", False), (1, True), (90, True)],
)
def test_ci_artifact_uploads_need_bounded_retention(days: Any, ok: bool) -> None:
    step: dict[str, Any] = {
        "uses": "actions/upload-artifact@v4",
        "with": {"name": "a", "path": "p"},
    }
    if days is not None:
        step["with"]["retention-days"] = days
    text = yaml.safe_dump({"jobs": {"j": {"steps": [{"run": "true"}, step]}}})
    assert (upload_problems("w.yml", text, 90) == []) is ok


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("10.35kB", 10350),
        ("1.148MB", 1148000),
        ("0B", 0),
        ("2GB", 2 * 10**9),
        ("1.5GiB", int(1.5 * 2**30)),
    ],
)
def test_docker_sizes_parse(text: str, value: int) -> None:
    assert parse_size(text) == value


def test_unreadable_size_is_unavailable() -> None:
    with pytest.raises(Unavailable):
        parse_size("lots")


def test_volume_sizes_from_docker_df() -> None:
    rows = [{"Name": "cap-platform_nats-data", "Size": "10.35kB"}]
    assert volume_sizes(lambda command: json.dumps(rows)) == {
        "cap-platform_nats-data": 10350
    }


def test_usage_compares_measured_bytes_with_quotas() -> None:
    projects = {
        "infra/compose/compose.yaml": "cap-platform",
        "infra/observability/compose.yaml": "cap-observability",
    }
    volumes = {"cap-platform_qdrant-data": 3 * 2**30, "cap-platform_postgres-data": 100}
    usages = {u.cls: u for u in measure(POLICY, projects, volumes, {"RC-D": 5})}
    assert usages["retrieval-projection"].status == "OVER_QUOTA"
    assert usages["canonical-databases"].status == "WITHIN"
    assert (
        usages["telemetry"].status == "UNMEASURED"
    )  # volume absent: never assumed empty
    assert usages["artifacts-ephemeral"].used_bytes == 5
    assert usages["artifacts-rebuildable"].used_bytes == 0
    unmeasured = measure(POLICY, projects, volumes, None)
    assert {u.cls: u.status for u in unmeasured}["artifacts-critical"] == "UNMEASURED"


def test_usage_status_rules() -> None:
    assert Usage("c", "s", None, 10).status == "UNMEASURED"
    assert Usage("c", "s", 11, 10).status == "OVER_QUOTA"
    assert Usage("c", "s", 10, 10).status == "WITHIN"
    assert Usage("c", "s", 10**12, None).status == "WITHIN"


MOUNTS = "/dev/sda2 / ext4 rw 0 0\n/dev/sdb1 /var/lib/docker xfs rw 0 0\n/dev/sdc1 /data\\040x ext4 rw 0 0\n"


@pytest.mark.parametrize(
    ("path", "point"),
    [
        ("/var/lib/docker/volumes", "/var/lib/docker"),
        ("/var/lib/dockerx", "/"),
        ("/home/u", "/"),
        ("/data x/y", "/data x"),
    ],
)
def test_mount_point_is_the_longest_prefix(path: str, point: str) -> None:
    assert mount_point(Path(path), MOUNTS) == point


def _stats(free: int, total: int) -> os.statvfs_result:
    return os.statvfs_result((4096, 4096, total, free, free, 0, 0, 0, 0, 255))


def test_headroom_below_twenty_percent_fails() -> None:
    stats = {"/": _stats(50, 100), "/var/lib/docker": _stats(19, 100)}
    ratios, problems = headroom(
        [Path("/home"), Path("/var/lib/docker/x")], 0.20, MOUNTS, lambda p: stats[p]
    )
    assert ratios == {"/": 0.5, "/var/lib/docker": 0.19}
    assert problems == [
        "/var/lib/docker: 19.0% free, below the required 20% (NFR-RES-004)"
    ]


def test_headroom_at_the_limit_passes() -> None:
    _, problems = headroom([Path("/x")], 0.20, MOUNTS, lambda p: _stats(20, 100))
    assert problems == []


def test_unreadable_filesystem_is_unavailable() -> None:
    def refuse(point: str) -> os.statvfs_result:
        raise PermissionError(point)

    with pytest.raises(Unavailable):
        headroom([Path("/x")], 0.20, MOUNTS, refuse)


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        (None, False),
        ("{}", False),
        ('{"builder": {"gc": {"enabled": true, "defaultKeepStorage": "50GB"}}}', False),
        (
            '{"builder": {"gc": {"enabled": false, "defaultKeepStorage": "20GB"}}}',
            False,
        ),
        (
            '{"builder": {"gc": {"enabled": true, "defaultKeepStorage": "20GB"}}, "log-driver": "json-file"}',
            True,
        ),
    ],
)
def test_host_build_cache_bound(text: str | None, ok: bool) -> None:
    problems = host_problems(POLICY, text)
    assert (problems == []) is ok
    if not ok:
        assert "defaultKeepStorage" in problems[0] and "sudo" in problems[0]


def test_malformed_daemon_json_is_unavailable() -> None:
    with pytest.raises(Unavailable):
        host_problems(POLICY, "{")
