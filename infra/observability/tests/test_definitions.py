"""Static checks of the observability runtime definitions (no Docker needed).

They keep the Compose file and Collector pipeline honest between integration
runs: pinned images, localhost-only ports, memory limits, credentials only from
the environment, and pipelines that reference what they define.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

HERE = Path(__file__).resolve().parents[1]
COMPOSE: dict[str, Any] = yaml.safe_load((HERE / "compose.yaml").read_text("utf-8"))
COLLECTOR: dict[str, Any] = yaml.safe_load(
    (HERE / "otel-collector.yaml").read_text("utf-8")
)
SERVICES: dict[str, Any] = COMPOSE["services"]


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_images_are_pinned_to_exact_releases(name: str) -> None:
    image = SERVICES[name]["image"]
    repository, _, tag = image.rpartition(":")
    assert repository and "/" in repository, image
    assert re.fullmatch(r"v?\d+\.\d+\.\d+", tag), f"{image}: pin an exact release"


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_ports_bind_localhost_only(name: str) -> None:
    for port in SERVICES[name].get("ports", []):
        assert str(port).startswith("127.0.0.1:"), f"{name}: {port}"


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_memory_limits_protect_the_single_host(name: str) -> None:
    limit = SERVICES[name]["deploy"]["resources"]["limits"]["memory"]
    assert re.fullmatch(r"\d+[mg]", limit), limit


def test_credentials_only_from_required_environment() -> None:
    o2 = SERVICES["openobserve"]["environment"]
    collector = SERVICES["otel-collector"]["environment"]
    for value in (
        o2["ZO_ROOT_USER_EMAIL"],
        o2["ZO_ROOT_USER_PASSWORD"],
        collector["O2_BASIC_AUTH"],
    ):
        assert re.fullmatch(r"\$\{[A-Z0-9_]+:\?.+\}", value), value
    headers = COLLECTOR["exporters"]["otlphttp/openobserve"]["headers"]
    assert headers["Authorization"] == "Basic ${env:O2_BASIC_AUTH}"


def test_collector_runs_as_the_invoking_user() -> None:
    # A private workspace (mode 0600/0640) must still be readable by the Collector.
    assert (
        SERVICES["otel-collector"]["user"]
        == "${CAP_OBS_UID:-10001}:${CAP_OBS_GID:-10001}"
    )
    script = (HERE / "stack.sh").read_text("utf-8")
    assert 'CAP_OBS_UID="${CAP_OBS_UID:-$(id -u)}"' in script


def test_telemetry_phone_home_is_disabled() -> None:
    assert SERVICES["openobserve"]["environment"]["ZO_TELEMETRY"] == "false"


@pytest.mark.parametrize("signal", ["logs", "metrics", "traces"])
def test_every_signal_has_a_complete_pipeline(signal: str) -> None:
    pipeline = COLLECTOR["service"]["pipelines"][signal]
    for kind in ("receivers", "processors", "exporters"):
        for name in pipeline[kind]:
            assert name in COLLECTOR[kind], f"{signal}: undefined {kind[:-1]} {name}"
    assert pipeline["processors"][0] == "memory_limiter", "memory_limiter goes first"
    assert pipeline["exporters"] == ["otlphttp/openobserve"]


def test_collector_ports_match_compose() -> None:
    published = {str(p).rsplit(":", 1)[1] for p in SERVICES["otel-collector"]["ports"]}
    protocols = COLLECTOR["receivers"]["otlp"]["protocols"]
    listening = {
        protocols["grpc"]["endpoint"].rsplit(":", 1)[1],
        protocols["http"]["endpoint"].rsplit(":", 1)[1],
        COLLECTOR["extensions"]["health_check"]["endpoint"].rsplit(":", 1)[1],
    }
    assert published == listening
    assert "health_check" in COLLECTOR["service"]["extensions"]


def test_exporter_targets_the_compose_service() -> None:
    endpoint = COLLECTOR["exporters"]["otlphttp/openobserve"]["endpoint"]
    assert endpoint == "http://openobserve:5080/api/default"
    assert "openobserve" in SERVICES


def test_command_center_web_uses_the_approved_log_and_health_schemas() -> None:
    root = HERE.parents[1]
    config = (root / "services/command-center-web/nginx.conf").read_text("utf-8")
    assert "cap.log/v1 access record" in config
    assert '"service":"command-center-web"' in config
    assert '"environment":"demo"' in config
    assert '"request_id":"$request_id"' in config
    assert '"path":"$uri"' in config  # query strings and headers are not logged
    assert config.count("access_log /dev/stdout cap_log_json;") == 1
    assert "access_log /dev/stdout cap_log_json;" in config
    assert "location = /healthz" in config
    assert '"schema":"cap.health/v1"' in config
    assert SERVICES["otel-collector"] is not None
    platform = yaml.safe_load((root / "infra/compose/compose.yaml").read_text("utf-8"))
    assert (
        platform["services"]["demo-ui"]["healthcheck"]["test"][-1]
        == "http://127.0.0.1:8080/healthz"
    )


def test_stack_script_is_valid_bash_and_prints_secrets_only_in_env() -> None:
    script = HERE / "stack.sh"
    subprocess.run(["bash", "-n", str(script)], check=True)
    text = script.read_text("utf-8")
    body = text.split('case "${1:-}" in', 1)[1]
    branches = re.split(r"\n  (\w+)\)\n", body)
    printing = {
        branches[i]
        for i in range(1, len(branches) - 1, 2)
        if "O2_ROOT_PASSWORD}" in branches[i + 1] and "echo" in branches[i + 1]
    }
    assert printing == {"env"}


DASHBOARDS = sorted((HERE / "dashboards").glob("*.json"))


@pytest.mark.parametrize("path", DASHBOARDS, ids=[p.stem for p in DASHBOARDS])
def test_dashboards_are_valid_openobserve_v8(path: Path) -> None:
    import json

    board = json.loads(path.read_text("utf-8"))
    assert board["version"] == 8 and board["title"] and board["description"]
    panels = [p for tab in board["tabs"] for p in tab["panels"]]
    assert panels and len({p["id"] for p in panels}) == len(panels)
    for panel in panels:
        layout = panel["layout"]
        assert layout["x"] >= 0 and layout["x"] + layout["w"] <= 192, panel["id"]
        (query,) = panel["queries"]
        fields = query["fields"]
        assert fields["stream_type"] in {"logs", "metrics", "traces"}
        assert isinstance(fields["filter"], dict)  # OpenObserve requires an object
        assert fields["x"] and fields["y"]
        assert query["customQuery"] is True and query["query"].startswith("SELECT ")
        assert "promql_legend" in query["config"] and "show_legends" in panel["config"]


def test_dashboard_importer_is_valid_python() -> None:
    import py_compile

    py_compile.compile(str(HERE / "dashboards.py"), doraise=True)


def test_stack_pulls_pinned_images_with_retry_and_mirror() -> None:
    """A registry quota error must not fail CI, and Compose must run the pins."""
    script = (HERE / "stack.sh").read_text("utf-8")
    assert "ensure_images" in script and "up --detach --pull never" in script
    o2 = SERVICES["openobserve"]["image"]
    assert o2.startswith("public.ecr.aws/zinclabs/openobserve:")
    assert "docker.io/openobserve/openobserve:${1##*:}" in script  # same tag


def test_collector_joins_the_shared_telemetry_network() -> None:
    """WP-OBS-001: platform services send OTLP to otel-collector:4318 on cap-telemetry."""
    assert COMPOSE["networks"]["telemetry"] == {"name": "cap-telemetry"}
    assert set(SERVICES["otel-collector"]["networks"]) == {"default", "telemetry"}
    assert "telemetry" not in SERVICES["openobserve"].get("networks", [])
    script = (HERE / "stack.sh").read_text("utf-8")
    assert "docker network create" not in script  # compose labels it in both projects
