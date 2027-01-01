"""Static checks of the platform Compose definition (WP-PLAT-001; no Docker needed).

They hold the runtime definition to the rules of 02 between integration runs:
the canonical profile set, the `infra` layer in every profile, exact image
pins, localhost-only ports, a health check and a memory limit for every
service, a bounded memory budget, and credentials only from the environment.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

HERE = Path(__file__).resolve().parents[1]
COMPOSE: dict[str, Any] = yaml.safe_load((HERE / "compose.yaml").read_text("utf-8"))
SERVICES: dict[str, Any] = COMPOSE["services"]

# 02 "Local Development Environment": minimum logical profiles.
CANONICAL_PROFILES = {
    "infra",
    "core",
    "vision",
    "ai",
    "planning",
    "platform",
    "full",
    "e2e",
}
# 02: PostgreSQL, event backbone, S3-compatible object storage, cache, identity provider.
INFRA = {"postgres", "nats", "seaweedfs", "valkey", "keycloak"}
INFRA_MEMORY_BUDGET_MIB = 3 * 1024


def mebibytes(value: str) -> int:
    match = re.fullmatch(r"(\d+)([mg])", str(value).lower())
    assert match, f"memory limit {value!r} must be like 512m or 1g"
    number, unit = int(match[1]), match[2]
    return number * 1024 if unit == "g" else number


def test_infra_layer_is_complete() -> None:
    assert set(SERVICES) >= INFRA


def test_nats_password_environment_expansions_are_parser_safe() -> None:
    config = COMPOSE["configs"]["nats-server-conf"]["content"]
    for identity in ("RELAY", "TWIN", "BFF", "MONITOR"):
        assert f"password: $$CAP_NATS_{identity}_PASSWORD" in config
    stack = (HERE / "stack.sh").read_text("utf-8")
    assert "secret() { printf 's'; od -An -N16 -tx1" in stack
    assert '[[ "${!var}" =~ ^[0-9.] ]]' in stack


def test_temporal_schema_uses_databases_created_by_identity_bootstrap() -> None:
    temporal_schema = SERVICES["temporal-schema"]
    command = " ".join(temporal_schema["command"])
    assert "create-database" not in command
    assert temporal_schema["depends_on"]["postgres-identities"]["condition"] == (
        "service_completed_successfully"
    )


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_profiles_are_canonical(name: str) -> None:
    profiles = set(SERVICES[name].get("profiles", []))
    assert profiles, f"{name}: every service belongs to explicit profiles"
    assert profiles <= CANONICAL_PROFILES, f"{name}: {profiles - CANONICAL_PROFILES}"
    if name in INFRA:
        assert profiles == CANONICAL_PROFILES, f"{name}: infra is in every profile"


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_images_are_pinned_to_exact_releases(name: str) -> None:
    image = SERVICES[name]["image"]
    reference, _, digest = image.partition("@")
    if (
        digest
    ):  # WP-PLAT-005 / NFR-REP-007: an exact release, additionally digest-pinned
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest), f"{image}: bad digest"
    repository, _, tag = reference.rpartition(":")
    assert repository, image
    assert re.fullmatch(
        r"v?\d+\.\d+(\.\d+)?(-[a-z0-9.]+)?", tag
    ), f"{image}: pin an exact release"
    assert "latest" not in tag


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_ports_bind_localhost_only(name: str) -> None:
    for port in SERVICES[name].get("ports", []):
        assert str(port).startswith("127.0.0.1:"), f"{name}: {port}"


def one_shot(service: dict[str, Any]) -> bool:
    """A setup job (WP-PLAT-003): runs to completion, never restarted."""
    return service.get("restart") == "no"


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_every_service_has_health_check_and_memory_limit(name: str) -> None:
    service = SERVICES[name]
    mebibytes(service["deploy"]["resources"]["limits"]["memory"])
    if not one_shot(service):
        assert service.get("healthcheck", {}).get("test"), f"{name}: health check"
        return
    # A one-shot job has no running state to probe: it publishes no port and
    # starts only once everything it needs is healthy or has completed.
    assert not service.get("ports"), f"{name}: a setup job publishes no port"
    needs = service.get("depends_on")
    assert isinstance(needs, dict) and needs, f"{name}: a setup job declares its needs"
    for dependency, condition in needs.items():
        assert condition.get("condition") in {
            "service_healthy",
            "service_completed_successfully",
        }, f"{name} -> {dependency}: wait for health or completion"


def test_postgres_health_waits_for_the_real_server() -> None:
    """WP-PLAT-003: never healthy on initdb's socket-only temporary server."""
    check = SERVICES["postgres"]["healthcheck"]
    assert "-h 127.0.0.1" in check["test"][1]
    assert int(check["start_period"].removesuffix("s")) >= 180


# Services that configure cap_observability telemetry (WP-OBS-001).
INSTRUMENTED = {
    "ai-intelligence",
    "demo-bff",
    "demo-core",
    "demo-relay",
    "demo-simulator-api",
    "demo-twin",
    "demo-twin-api",
}


@pytest.mark.parametrize("name", sorted(INSTRUMENTED))
def test_instrumented_services_reach_the_collector(name: str) -> None:
    """WP-OBS-001: OTLP goes to otel-collector on the shared cap-telemetry network."""
    service = SERVICES[name]
    endpoint = service["environment"]["OTEL_EXPORTER_OTLP_ENDPOINT"]
    assert endpoint == "${OTEL_EXPORTER_OTLP_ENDPOINT:-http://otel-collector:4318}"
    assert set(service["networks"]) == {"default", "telemetry"}


def test_telemetry_network_is_shared_and_never_owned_by_one_stack() -> None:
    network = COMPOSE["networks"]["telemetry"]
    assert network == {"name": "cap-telemetry"}  # not external: mfgctl up works too
    script = (HERE / "stack.sh").read_text("utf-8")
    assert "docker network create" not in script  # compose labels it in both projects


def test_infra_memory_budget() -> None:
    total = sum(
        mebibytes(SERVICES[n]["deploy"]["resources"]["limits"]["memory"]) for n in INFRA
    )
    assert total <= INFRA_MEMORY_BUDGET_MIB, f"infra limits sum to {total} MiB"


def test_stack_script_knows_the_canonical_profiles() -> None:
    script = (HERE / "stack.sh").read_text("utf-8")
    match = re.search(r"PROFILES_ALL=\(([^)]*)\)", script)
    assert match and set(match[1].split()) == CANONICAL_PROFILES
    assert "--wait" in script and "add-mask" in script and "smoke)" in script


def test_simulator_snapshot_role_isolated_from_twin_and_core_credentials() -> None:
    script = (HERE / "stack.sh").read_text("utf-8")
    compose = (HERE / "compose.yaml").read_text("utf-8")
    secret_vars = script.split("SECRET_VARS=(", 1)[1].split(")", 1)[0]
    assert "CAP_SIMULATOR_RUNTIME_PASSWORD" in secret_vars
    assert "CAP_SIMULATOR_RUNTIME_ROLE: cap_simulator_runtime" in compose
    assert "CAP_SIMULATOR_DSN=postgresql://cap_simulator_runtime:" in script
    bff_env_index = script.index('> "${STATE_DIR}/demo-bff.env"')
    simulator_dsn_index = script.index("CAP_SIMULATOR_DSN=", bff_env_index - 250)
    bootstrap_env_index = script.index('> "${STATE_DIR}/demo-simulator-producer.env"')
    assert 0 < bff_env_index - simulator_dsn_index < 250
    simulator_env_definition = script[bootstrap_env_index - 600 : bootstrap_env_index]
    assert (
        "CAP_SIMULATOR_DSN=postgresql://cap_simulator_runtime:%s"
        in simulator_env_definition
    )
    assert "CAP_CORE_IDENTITY_CLIENT_SECRET=%s" in simulator_env_definition
    assert "CAP_KEYCLOAK_SIMULATOR_HISTORY_CLIENT_SECRET" in simulator_env_definition
    assert (
        "CAP_CORE_HISTORY_FACTS_CLIENT_ID=cap-simulator-history-core-lifecycle-reader"
        in script
    )
    assert (
        "CAP_CORE_HISTORY_FACTS_SCOPE=core:simulator-history-lifecycle:read" in script
    )
    assert "CAP_CORE_HISTORY_FACTS_CLIENT_SECRET=%s" in simulator_env_definition
    assert (
        "CAP_KEYCLOAK_SIMULATOR_HISTORY_CORE_LIFECYCLE_READER_CLIENT_SECRET"
        in simulator_env_definition
    )
    seed_env_definition = script[
        script.index("CAP_CORE_DSN=postgresql://cap_core_runtime:") : script.index(
            '> "${STATE_DIR}/demo-seed.env"'
        )
    ]
    assert "CAP_SIMULATOR_DSN" not in seed_env_definition
    core_env_definition = script[
        script.index('> "${STATE_DIR}/demo-core.env"') - 300 : script.index(
            '> "${STATE_DIR}/demo-core.env"'
        )
    ]
    assert "CAP_SIMULATOR_DSN" not in core_env_definition
    assert (
        "CAP_SERVICE_AUTH_ALLOWED_CLIENTS=cap-twin,cap-automation-dispatch,cap-automation-schedule-activation,cap-simulator-history,cap-automation-policy-reader,cap-operations-bff,cap-simulator-history-core-lifecycle-reader,cap-ai-core-reader"
        in script
    )
    assert "CAP_CORE_HISTORY_FACTS_CLIENT_SECRET" not in core_env_definition


def test_schedule_activation_facts_reader_secret_is_core_only() -> None:
    script = (HERE / "stack.sh").read_text("utf-8")
    secret_vars = script.split("SECRET_VARS=(", 1)[1].split(")", 1)[0]
    secret_name = "CAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_SECRET"
    assert secret_name in secret_vars
    core_end = script.index('> "${STATE_DIR}/demo-core.env"')
    core_start = script.rfind("printf '", 0, core_end)
    core_definition = script[core_start:core_end]
    assert secret_name in core_definition
    assert (
        "CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_ID=cap-core-schedule-activation-facts-reader"
        in core_definition
    )
    assert (
        "CAP_SCHEDULE_ACTIVATION_FACTS_SIMULATOR_SCOPE=simulator:world-context:read"
        in core_definition
    )
    assert (
        "CAP_SERVICE_AUTH_ALLOWED_CLIENTS=cap-ai-intelligence,cap-core-schedule-activation-facts-reader"
        in script
    )
    twin_start = script.rfind('"${STATE_DIR}/demo-twin.env"', 0, core_end)
    assert secret_name not in script[twin_start:core_end]


def test_vision_query_has_distinct_least_privilege_database_binding() -> None:
    script = (HERE / "stack.sh").read_text("utf-8")
    migration = SERVICES["vision-migrate"]
    query = SERVICES["vision-observation-query"]
    assert set(query["profiles"]) == {"vision", "ai", "platform", "full", "e2e"}
    assert query["depends_on"]["vision-migrate"]["condition"] == (
        "service_completed_successfully"
    )
    assert "cap_vision_reader" in script
    assert "CAP_VISION_READ_AUDIENCE=vision-service" in script
    assert "CAP_VISION_READ_CLIENT_ID=cap-simulator-history-vision-reader" in script
    assert (
        "CAP_VISION_READ_ALLOWED_CLIENTS=cap-simulator-history-vision-reader,cap-ai-vision-reader"
        in script
    )
    assert (
        "cap_vision_runtime" in COMPOSE["configs"]["postgres-identities-sql"]["content"]
    )
    assert (
        "cap_vision_reader" in COMPOSE["configs"]["postgres-identities-sql"]["content"]
    )
    assert migration["command"] == ["python", "-m", "cap_demo_runtime.vision_migrate"]
    assert migration["env_file"][0]["path"].endswith("vision-migrate.env")
    migration_env_end = script.index('> "${STATE_DIR}/vision-migrate.env"')
    migration_env_start = script.rfind("printf '", 0, migration_env_end)
    migration_env = script[migration_env_start:migration_env_end]
    assert "CAP_MIGRATION_PASSWORD" in migration_env
    assert "CAP_VISION_RUNTIME_PASSWORD" not in migration_env
    query_env_start = script.index("CAP_VISION_DATABASE_URL=")
    query_env_end = script.index('> "${STATE_DIR}/vision-query.env"', query_env_start)
    query_env = script[query_env_start:query_env_end]
    assert "cap_vision_reader" in query_env
    assert "cap_vision_runtime" not in query_env
    assert "CAP_MIGRATION_PASSWORD" not in query_env


def test_automation_history_is_composed_with_distinct_runtime_roles() -> None:
    script = (HERE / "stack.sh").read_text("utf-8")
    api = SERVICES["automation-history-api"]
    worker = SERVICES["automation-history-worker"]
    assert set(api["profiles"]) == {"ai", "planning", "platform", "full", "e2e"}
    assert set(worker["profiles"]) == {"planning", "platform", "full", "e2e"}
    assert api["command"] == ["python", "-m", "automation.history_api"]
    assert worker["command"] == ["python", "-m", "automation.history_worker"]
    assert api["depends_on"]["demo-migrate"]["condition"] == (
        "service_completed_successfully"
    )
    assert worker["depends_on"]["temporal"]["condition"] == "service_healthy"
    assert worker["depends_on"]["temporal-namespace"]["condition"] == "service_healthy"
    clients = json.loads((HERE / "service_clients.json").read_text("utf-8"))
    scope_names = {scope["name"] for scope in clients["scopes"]}
    assert "automation:workflow-history:read" in scope_names
    assert "cap_automation_history_reader" in script
    assert "cap_automation_runtime" in script
    api_env_start = script.index("CAP_AUTOMATION_HISTORY_DSN=")
    api_env_end = script.index('> "${STATE_DIR}/automation-history-api.env"')
    api_env = script[api_env_start:api_env_end]
    assert "cap_automation_history_reader" in api_env
    assert "cap_automation_runtime" not in api_env
    assert "approval_audit" not in api_env.lower()
    worker_env_start = script.index("CAP_AUTOMATION_HISTORY_DSN=", api_env_end)
    worker_env_end = script.index('> "${STATE_DIR}/automation-history-worker.env"')
    worker_env = script[worker_env_start:worker_env_end]
    assert "CAP_AUTOMATION_HISTORY_DSN=postgresql://cap_automation_runtime:%s@" in (
        worker_env
    )
    audit_role = "cap_automation_approval_audit_reader"
    assert f"CAP_APPROVAL_AUDIT_DSN=postgresql://{audit_role}:%s@" in worker_env
    assert (
        '"${CAP_AUTOMATION_RUNTIME_PASSWORD}" '
        '"${CAP_AUTOMATION_APPROVAL_AUDIT_READER_PASSWORD}"'
    ) in worker_env
    assert "cap_automation_history_reader" not in worker_env
    # demo-migrate provisions the role; the audit schema owner grants to it.
    audit_migration = SERVICES["hitl-migrate"]
    for migration in (SERVICES["demo-migrate"], audit_migration):
        environment = migration["environment"]
        assert environment["CAP_AUTOMATION_APPROVAL_AUDIT_READER_ROLE"] == audit_role
    for service, dependency in (
        (audit_migration, "demo-migrate"),
        (worker, "hitl-migrate"),
    ):
        assert service["depends_on"][dependency]["condition"] == (
            "service_completed_successfully"
        )
    assert set(worker["profiles"]) <= set(audit_migration["profiles"])
    identities = json.loads((HERE / "service_identities.json").read_text("utf-8"))
    holders = {
        name
        for name, entry in identities["services"].items()
        if "CAP_AUTOMATION_APPROVAL_AUDIT_READER_PASSWORD" in entry["secrets"]
    }
    assert holders == {"demo-migrate", "automation-history-worker"}
    for service in (api, worker):
        environment = service["environment"]
        assert environment["CAP_ENVIRONMENT"] == "demo"
        assert environment["CAP_ENVIRONMENT_CLASS"] == "DEMO"
        assert environment["CAP_RELEASE_ID"] == "0.1.0"
        assert "OTEL_EXPORTER_OTLP_ENDPOINT" in environment


def test_rag_registry_has_distinct_restricted_migration_and_runtime_roles() -> None:
    script = (HERE / "stack.sh").read_text("utf-8")
    sql = COMPOSE["configs"]["postgres-identities-sql"]["content"]
    for role in ("cap_rag_migrator", "cap_rag_runtime"):
        assert f"'{role}'" in sql.split("\\gexec")[0]
    assert "('cap_rag_migrator', :'rag_migration_pw')" in sql
    assert "('cap_rag_runtime', :'rag_runtime_pw')" in sql
    assert "ALTER ROLE cap_rag_runtime NOINHERIT;" in sql
    assert "GRANT CREATE ON DATABASE cap TO cap_rag_migrator;" in sql
    assert "cap_rag_runtime TO" not in sql and "GRANT cap_rag_migrator" not in sql
    for var in ("CAP_RAG_MIGRATION_PASSWORD", "CAP_RAG_RUNTIME_PASSWORD"):
        assert (
            f"\\getenv {var.replace('CAP_RAG_', 'rag_').replace('_PASSWORD', '_pw').lower()} {var}"
            in sql
        )
        secret_vars = script[
            script.index("SECRET_VARS=(") : script.index(
                ")", script.index("SECRET_VARS=(")
            )
        ]
        assert var in secret_vars
    identities_start = script.index("printf 'PGPASSWORD=")
    identities = script[
        identities_start : script.index("postgres-identities.env", identities_start)
    ]
    assert "CAP_RAG_MIGRATION_PASSWORD" in identities
    assert "CAP_RAG_RUNTIME_PASSWORD" in identities
    env = script[script.index("  env)") : script.index("  status)")]
    assert "CAP_RAG_MIGRATION_DSN=postgresql://cap_rag_migrator:" in env
    assert "CAP_RAG_RUNTIME_DSN=postgresql://cap_rag_runtime:" in env
    assert "CAP_RAG_RUNTIME_ROLE=cap_rag_runtime" in env
    # No long-running service receives either RAG registry credential.
    for name, service in SERVICES.items():
        assert "CAP_RAG_" not in json.dumps(service.get("environment", {})), name


def test_ai_agent_runs_use_distinct_migration_and_runtime_roles() -> None:
    script = (HERE / "stack.sh").read_text("utf-8")
    sql = COMPOSE["configs"]["postgres-identities-sql"]["content"]
    migration = SERVICES["ai-agent-run-migrate"]
    ai = SERVICES["ai-intelligence"]
    assert migration["command"] == [
        "/bin/sh",
        "-c",
        "cap-agent-run-migrate && touch /tmp/cap-ai-agent-run-migrate.done",
    ]
    assert migration["restart"] == "no"
    assert migration["user"] == "10001:10001"
    assert migration["depends_on"]["postgres-identities"]["condition"] == (
        "service_completed_successfully"
    )
    assert migration["depends_on"]["demo-migrate"]["condition"] == (
        "service_completed_successfully"
    )
    assert ai["depends_on"]["ai-agent-run-migrate"]["condition"] == (
        "service_completed_successfully"
    )
    migration_env = script[
        script.index("CAP_AI_MIGRATION_DATABASE_URL=") : script.index(
            '> "${STATE_DIR}/ai-agent-run-migrate.env"'
        )
    ]
    ai_env = script[
        script.index("CAP_AI_DATABASE_URL=") : script.index(
            '> "${STATE_DIR}/ai-intelligence.env"'
        )
    ]
    assert "cap_ai_migrator" in migration_env
    assert "CAP_AI_MIGRATION_PASSWORD" in migration_env
    assert "cap_ai_runtime" in ai_env
    assert "CAP_AI_RUNTIME_PASSWORD" in ai_env
    assert "cap_core_runtime" not in ai_env
    assert "CAP_AI_MIGRATION_PASSWORD" not in ai_env
    assert "cap_ai_migrator" in sql and "cap_ai_runtime" in sql
    assert "ALTER ROLE cap_ai_runtime NOINHERIT;" in sql
    assert "ALTER ROLE cap_ai_migrator NOINHERIT;" in sql
    assert "GRANT CREATE ON DATABASE cap TO cap_ai_migrator;" in sql
    assert "ALTER SCHEMA ai_intelligence OWNER TO cap_ai_migrator" in sql
    assert "ALTER TABLE ai_intelligence.agent_runs OWNER TO cap_ai_migrator" in sql
    assert (
        "REVOKE ALL ON TABLE ai_intelligence.agent_runs FROM cap_core_runtime, PUBLIC"
        in sql
    )
    migration_sql = (
        HERE.parent.parent
        / "packages/agent-run-store/src/cap_agent_run_store/migrations/0001_agent_runs.sql"
    ).read_text("utf-8")
    assert "GRANT USAGE ON SCHEMA ai_intelligence TO cap_ai_runtime;" in migration_sql
    assert (
        "GRANT SELECT, INSERT, UPDATE ON TABLE ai_intelligence.agent_runs TO cap_ai_runtime;"
        in migration_sql
    )
    assert "GRANT ALL" not in migration_sql


def test_synthetic_history_identity_seed_is_opt_in() -> None:
    environment = SERVICES["demo-seed"].get("environment", {})
    assert (
        environment.get("CAP_ENABLE_SYNTHETIC_HISTORY_SEED")
        == "${CAP_ENABLE_SYNTHETIC_HISTORY_SEED:-0}"
    )


def test_temporal_namespace_health_checks_registered_state_over_http() -> None:
    probe = SERVICES["temporal-namespace"]["healthcheck"]["test"]
    assert probe[0] == "CMD-SHELL"
    assert "api/v1/namespaces/$$CAP_TEMPORAL_NAMESPACE" in probe[1]
    assert '"state":"NAMESPACE_STATE_REGISTERED"' in probe[1]
    assert "temporal operator namespace describe" not in probe[1]
    assert SERVICES["temporal-namespace"]["healthcheck"]["timeout"] == "10s"


def test_temporal_namespace_registration_retries_are_bounded() -> None:
    command = " ".join(SERVICES["temporal-namespace"]["command"])
    assert '"$$attempt" -lt 30' in command
    assert "temporal operator namespace describe" in command
    assert "temporal operator namespace create" in command
    assert "temporal operator namespace update" in command
    assert "sleep 2" in command
    assert "failed after 30 attempts" in command


def _run_temporal_namespace_command(
    tmp_path: Path, mode: str
) -> subprocess.CompletedProcess[str]:
    command = " ".join(SERVICES["temporal-namespace"]["command"]).replace("$$", "$")
    temporal = tmp_path / "temporal"
    temporal.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$3" >> "$TEMPORAL_CALLS"\n'
        'case "$3" in\n'
        "  describe)\n"
        "    count=$(grep -c '^describe$' \"$TEMPORAL_CALLS\" || true)\n"
        '    [ "$TEMPORAL_MODE" = exhaust ] && exit 1\n'
        '    [ "$count" -ge 3 ] ;;\n'
        "  create) exit 0 ;;\n"
        "  update)\n"
        "    count=$(grep -c '^update$' \"$TEMPORAL_CALLS\" || true)\n"
        '    [ "$count" -ge 2 ] ;;\n'
        "  *) exit 2 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    temporal.chmod(0o755)
    sleeper = tmp_path / "sleep"
    sleeper.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    sleeper.chmod(0o755)
    calls = tmp_path / "calls.log"
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "TEMPORAL_CALLS": str(calls),
        "TEMPORAL_MODE": mode,
        "CAP_TEMPORAL_NAMESPACE": "cap",
    }
    return subprocess.run(
        ["/bin/sh", "-c", command],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )


def test_temporal_namespace_registration_retries_transient_errors(
    tmp_path: Path,
) -> None:
    result = _run_temporal_namespace_command(tmp_path, "retry")
    calls = (tmp_path / "calls.log").read_text("utf-8").splitlines()
    assert result.returncode == 0, result.stderr
    assert calls.count("describe") == 4
    assert calls.count("create") == 2
    assert calls.count("update") == 2


def test_temporal_namespace_registration_fails_closed_at_retry_bound(
    tmp_path: Path,
) -> None:
    result = _run_temporal_namespace_command(tmp_path, "exhaust")
    calls = (tmp_path / "calls.log").read_text("utf-8").splitlines()
    assert result.returncode == 1
    assert calls.count("describe") == 30
    assert calls.count("create") == 30
    assert "failed after 30 attempts" in result.stderr


# --------------------------------------------- mfgctl registry (DEP-003) ---

REPO = HERE.parents[1]
REGISTRY_PATH = REPO / "infra/mfgctl/capabilities.json"


def test_registry_conforms_to_the_mfgctl_contract() -> None:
    import json

    import jsonschema

    schema = json.loads(
        (REPO / "tools/mfgctl/schemas/capabilities.schema.json").read_text("utf-8")
    )
    jsonschema.validate(json.loads(REGISTRY_PATH.read_text("utf-8")), schema)


def test_registry_matches_the_composition() -> None:
    from mfgctl import registry

    loaded = registry.load(REPO, {})
    assert loaded.compose_files == ("infra/compose/compose.yaml",)
    assert {p.name for p in loaded.profiles} == CANONICAL_PROFILES
    for capability in loaded.capabilities:
        assert capability.profile in CANONICAL_PROFILES
        assert (REPO / capability.smoke[0]).is_file(), capability.smoke
    for scenario in loaded.scenarios:
        assert scenario.profile in CANONICAL_PROFILES


def test_credentials_never_in_the_definition() -> None:
    text = (HERE / "compose.yaml").read_text("utf-8")
    assert not re.search(r"(PASSWORD|SECRET|TOKEN)\s*:", text)
    for name in (
        "postgres",
        "keycloak",
        "temporal-schema",
        "temporal",
        "qdrant",
        "mlflow-init",
        "mlflow",
    ):
        (entry,) = SERVICES[name]["env_file"]
        assert entry["path"].startswith("${CAP_PLATFORM_STATE_DIR:-${HOME}/"), entry


def test_demo_relay_uses_demo_telemetry_resource() -> None:
    environment = SERVICES["demo-relay"]["environment"]
    assert environment["CAP_ENVIRONMENT"] == "demo"
    assert environment["CAP_ENVIRONMENT_CLASS"] == "DEMO"
    assert environment["CAP_RELEASE_ID"] == "0.1.0"
    assert "OTEL_EXPORTER_OTLP_ENDPOINT" in environment


EPHEMERAL_PORT_FLOOR = 32768  # Linux default ip_local_port_range starts here


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_host_ports_are_outside_the_ephemeral_range(name: str) -> None:
    for port in SERVICES[name].get("ports", []):
        match = re.search(r"\$\{[A-Z0-9_]+:-(\d+)\}:\d+$", str(port))
        assert match, f"{name}: host port must be ${{VAR:-default}}: {port}"
        assert int(match[1]) < EPHEMERAL_PORT_FLOOR, f"{name}: {port}"


def test_stack_script_defaults_match_the_definition() -> None:
    script = (HERE / "stack.sh").read_text("utf-8")
    defaults = dict(
        re.findall(r'(CAP_[A-Z_]+_PORT)="\$\{CAP_[A-Z_]+_PORT:-(\d+)\}"', script)
    )
    compose = (HERE / "compose.yaml").read_text("utf-8")
    declared = dict(re.findall(r"\$\{(CAP_[A-Z_]+_PORT):-(\d+)\}", compose))
    assert defaults == declared and declared


def test_mlflow_server_never_holds_the_s3_admin_identity() -> None:
    """WP-PLAT-003: only the one-shot init job creates the bucket; the server is bucket-scoped."""
    script = (HERE / "stack.sh").read_text("utf-8")
    (server_env,) = re.findall(
        r"printf 'MLFLOW_BACKEND_STORE_URI=[^\n]*\n[^\n]*mlflow\.env\"", script
    )
    assert "S3_ADMIN" not in server_env and "S3_MLFLOW_KEY" in server_env
    assert SERVICES["mlflow"]["env_file"][0]["path"].endswith("/mlflow.env")
    assert SERVICES["mlflow-init"]["env_file"][0]["path"].endswith("/mlflow-init.env")


# ------------------------------- WP-PLAT-003: dependency-ordered startup ---

# 02 Sequence I (host reboot / platform recovery): identity -> data stores (with the
# workflow-engine and artifact stores) -> event backbone -> application services.
STARTUP_LAYERS = {
    "keycloak": 0,
    "postgres": 1,
    "postgres-identities": 1,
    "seaweedfs": 1,
    "valkey": 1,
    "qdrant": 1,
    "temporal-schema": 1,
    "temporal": 1,
    "temporal-namespace": 1,
    "mlflow-init": 1,
    "mlflow": 1,
    "nats": 2,
    "demo-migrate": 3,
    "vision-migrate": 3,
    "ai-agent-run-migrate": 3,
    "hitl-migrate": 3,
    "scheduler-migrate": 3,
    "automation-history-api": 4,
    "automation-history-worker": 4,
    "demo-seed": 3,
    "demo-relay": 3,
    "demo-simulator-producer": 4,
    "demo-simulator-api": 4,
    "demo-core": 4,
    "vision-observation-query": 4,
    "demo-twin": 4,
    "demo-twin-api": 4,
    "ai-intelligence": 4,
    "hitl-approval": 4,
    "manufacturing-scheduler": 4,
    "schedule-validator": 4,
    "demo-bff": 4,
    "demo-ui": 4,
    "ingress": 5,
}


def layer_violations(services: dict[str, Any], layers: dict[str, int]) -> list[str]:
    """Waits that are not readiness, or that point to a later Sequence I layer."""
    found = []
    for name, service in services.items():
        for dependency, condition in (service.get("depends_on") or {}).items():
            if condition.get("condition") not in {
                "service_healthy",
                "service_completed_successfully",
            }:
                found.append(
                    f"{name} -> {dependency}: bare start order is not readiness"
                )
            elif layers[dependency] > layers[name]:
                found.append(
                    f"{name} (layer {layers[name]}) waits for {dependency} "
                    f"(layer {layers[dependency]}): against 02 Sequence I"
                )
    return found


def startup_cycle(services: dict[str, Any]) -> list[str] | None:
    """The first wait cycle found, as a path, or None."""
    state: dict[str, int] = {}

    def visit(name: str, path: list[str]) -> list[str] | None:
        if state.get(name) == 2:
            return None
        if state.get(name) == 1:
            return path + [name]
        state[name] = 1
        for dependency in services[name].get("depends_on") or {}:
            if cycle := visit(dependency, path + [name]):
                return cycle
        state[name] = 2
        return None

    for name in services:
        if cycle := visit(name, []):
            return cycle
    return None


def test_every_service_has_a_startup_layer() -> None:
    assert set(STARTUP_LAYERS) == set(SERVICES)


def test_dependencies_follow_sequence_i() -> None:
    """A service waits only for the health or completion of its own or an earlier layer."""
    assert layer_violations(SERVICES, STARTUP_LAYERS) == []


def test_startup_graph_has_no_cycle() -> None:
    """No health check can wait, directly or transitively, on a service that waits on it."""
    assert startup_cycle(SERVICES) is None


def test_ordering_checks_reject_broken_graphs() -> None:
    healthy = {"condition": "service_healthy"}
    later = {"keycloak": {"depends_on": {"nats": healthy}}, "nats": {}}
    assert layer_violations(later, {"keycloak": 0, "nats": 2})
    bare = {
        "temporal": {"depends_on": {"postgres": {"condition": "service_started"}}},
        "postgres": {},
    }
    assert layer_violations(bare, {"temporal": 1, "postgres": 1})
    loop = {"a": {"depends_on": {"b": healthy}}, "b": {"depends_on": {"a": healthy}}}
    assert startup_cycle(loop) == ["a", "b", "a"]


def test_platform_realm_carries_no_secret() -> None:
    """WP-PLAT-003: the realm is code; its client secret comes from the host's keycloak.env."""
    import json

    realm = json.loads(COMPOSE["configs"]["keycloak-platform-realm"]["content"])
    smoke = next(
        client
        for client in realm["clients"]
        if client["clientId"] == "cap-platform-smoke"
    )
    assert smoke["secret"] == "$${CAP_KEYCLOAK_SMOKE_CLIENT_SECRET}"
    assert smoke["serviceAccountsEnabled"] and not smoke["publicClient"]
    assert not smoke["directAccessGrantsEnabled"] and not smoke["standardFlowEnabled"]
    browser = next(
        client
        for client in realm["clients"]
        if client["clientId"] == "command-center-web"
    )
    assert browser["publicClient"] and browser["standardFlowEnabled"]
    script = (HERE / "stack.sh").read_text("utf-8")
    assert (
        "CAP_KEYCLOAK_SMOKE_CLIENT_SECRET"
        in script.split("SECRET_VARS=(", 1)[1].split(")")[0]
    )


def test_keycloak_service_clients_are_reconciled_before_workers_start() -> None:
    """WP-SEC-002/WP-PLAT-003: workers may request client credentials at startup."""
    script = (HERE / "stack.sh").read_text("utf-8")
    keycloak_start = script.index('"${COMPOSE[@]}" "${args[@]}" up keycloak')
    reconcile = script.index('python3 "${HERE}/keycloak_service_clients.py"')
    profile_start = script.index('"${COMPOSE[@]}" "${args[@]}" up --detach')
    assert keycloak_start < reconcile < profile_start


def test_demo_stale_injection_updates_both_twin_projection_records() -> None:
    """WP-TWIN-002: stale acceptance injects a coherent persisted Twin state."""
    demo = (HERE.parents[1] / "tools/demo-runtime/demo.sh").read_text("utf-8")
    freshness = demo.split("set_twin_freshness() {", 1)[1].split("\n}\n", 1)[0]
    assert "twin.projection_revision AS revision" in freshness
    assert "twin.facility_snapshot AS snapshot" in freshness
    assert "FOR UPDATE OF revision, snapshot" in freshness
    assert "UPDATE twin.projection_revision SET status=%s" in freshness
    assert "UPDATE twin.facility_snapshot SET projection_status=%s" in freshness


# ------------------------------ WP-PLAT-003: runtime readiness checklist ---

READINESS = __import__("json").loads((HERE / "readiness.json").read_text("utf-8"))
DEP_ROW = re.compile(
    r"^\| (DEP-\d{3}) \| DN-PLAT-INTEG → (\S+) \| RUNTIME \| (HARD|SOFT) \| (\S+) \| (\S+) \| "
    r"([^|]+?) \| [^|]+ \| [^|]+ \| [^|]+ \| ([^|]+?) \|",
    re.M,
)


def canonical_edges() -> dict[str, dict[str, str]]:
    text = (REPO / "docs/05_Dependency_Graph.md").read_text("utf-8")
    return {
        m[1]: {
            "consumer_node": m[2],
            "strength": m[3],
            "stage": m[4],
            "required_readiness": m[5],
            "need_by": m[6],
            "precise_requirement": m[7],
        }
        for m in DEP_ROW.finditer(text)
    }


def test_readiness_checklist_matches_05_exactly() -> None:
    """Every runtime edge out of DN-PLAT-INTEG is listed once, with 05's own values."""
    edges = canonical_edges()
    assert edges, "no DN-PLAT-INTEG runtime edge parsed from 05"
    items = {item["dep"]: item for item in READINESS["items"]}
    assert len(items) == len(READINESS["items"]), "duplicate checklist entry"
    assert set(items) == set(edges)
    for dep, edge in edges.items():
        assert {key: items[dep][key] for key in edge} == edge, dep


def test_readiness_checklist_points_to_real_services_and_checks() -> None:
    stacks = {"infra/compose": SERVICES}
    other = yaml.safe_load(
        (REPO / "infra/observability/compose.yaml").read_text("utf-8")
    )
    stacks["infra/observability"] = other["services"]
    for item in READINESS["items"]:
        services = stacks[item["stack"]]
        for name in item["services"]:
            assert name in services and not one_shot(services[name]), (
                item["dep"],
                name,
            )
        assert item["checks"], item["dep"]
        for check in item["checks"]:
            path, _, test = check.partition("::")
            text = (REPO / path).read_text("utf-8")
            assert not test or f"def {test}(" in text, (item["dep"], check)


def test_readiness_stacks_and_probes_match_the_compose_files() -> None:
    """The project names are the ones Docker labels containers with; probes name real services."""
    stacks = READINESS["stacks"]
    for stack, project in stacks.items():
        compose = yaml.safe_load((REPO / stack / "compose.yaml").read_text("utf-8"))
        assert compose["name"] == project, (stack, project)
    assert {item["stack"] for item in READINESS["items"]} <= set(stacks)
    observed = yaml.safe_load(
        (REPO / "infra/observability/compose.yaml").read_text("utf-8")
    )
    for service, spec in READINESS["probes"].items():
        assert service in observed["services"], service
        assert (
            "healthcheck" not in observed["services"][service]
        ), f"{service} has a Docker health check: drop its probe"
        assert spec["url"].startswith("http://127.0.0.1:"), service


def test_readiness_view_never_reports_a_missing_service_healthy() -> None:
    """A stack that is not running must give WAIT for its items, never OK."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("readiness", HERE / "readiness.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.service_health("cap-no-such-project") == {}
    assert module.probe("http://127.0.0.1:1/") == "unreachable"


# ------------------------------------------- WP-SEC-001: TLS browser ingress ---

CADDYFILE: str = COMPOSE["configs"]["ingress-caddyfile"]["content"]


def caddy_sites(text: str) -> dict[str, str]:
    """Top-level blocks of a Caddyfile, without their braces: address -> body."""
    sites: dict[str, str] = {}
    address: str | None = None
    body: list[str] = []
    depth = 0
    for line in text.splitlines():
        opening = depth == 0 and line.strip().endswith("{")
        depth += line.count("{") - line.count("}")
        if opening:
            address, body = line.strip()[:-1].strip(), []
        elif address is not None and depth == 0:
            sites[address] = "\n".join(body)
            address = None
        elif address is not None:
            body.append(line)
    return sites


def test_the_only_published_browser_listener_is_tls() -> None:
    """NFR-SEC-003: the published ingress port reaches the HTTPS site and nothing else."""
    sites = caddy_sites(CADDYFILE)
    assert set(sites) == {"", "https://localhost:8443", "http://:8081"}
    assert SERVICES["ingress"]["ports"] == ["127.0.0.1:${CAP_INGRESS_PORT:-29443}:8443"]
    tls_site = sites["https://localhost:8443"]
    assert "tls internal" in tls_site
    assert 'Strict-Transport-Security "max-age=31536000"' in tls_site
    # The plain-HTTP site serves the container health probe only and is never published.
    assert sites["http://:8081"].strip() == 'respond /healthz "ok" 200'
    assert "auto_https disable_redirects" in sites[""] and "admin off" in sites[""]


def test_hardened_ingress_image_preserves_caddy_run_arguments() -> None:
    service = SERVICES["ingress"]
    assert service["user"] == "100:100"
    assert service["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in service["security_opt"]
    assert service["image"] == "cap-platform/ingress:2.11.1"
    assert service["build"] == {"context": "ingress", "dockerfile": "Dockerfile"}
    dockerfile = (HERE / "ingress" / "Dockerfile").read_text("utf-8")
    assert 'ENTRYPOINT ["/usr/bin/caddy-unprivileged"]' in dockerfile
    assert (
        'CMD ["run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]'
        in dockerfile
    )
    assert '"caddy", "run"' not in dockerfile


def test_ingress_routes_only_the_platform_realm_and_the_ui() -> None:
    tls_site = caddy_sites(CADDYFILE)["https://localhost:8443"]
    assert "@identity path /realms/cap-platform/* /resources/*" in tls_site
    assert re.findall(r"reverse_proxy (\S+)", tls_site) == [
        "keycloak:8080",
        "demo-ui:8080",
    ]
    assert "/admin" not in tls_site and "/realms/master" not in tls_site
    assert "ingress" not in SERVICES["keycloak"].get("depends_on", {})


def test_bff_accepts_the_ingress_callback_paired_with_its_issuer() -> None:
    """The ingress pair leads both lists, so an exposure's appended pair stays aligned."""
    env = SERVICES["demo-bff"]["environment"]
    origin = "https://localhost:${CAP_INGRESS_PORT:-29443}"
    redirects = env["OPERATIONS_BFF_OIDC_REDIRECT_URIS"].split()
    issuers = env["OPERATIONS_BFF_OIDC_BROWSER_ISSUERS"].split()
    assert redirects == [
        f"{origin}/v1/session/callback",
        "${CAP_DEMO_OIDC_REDIRECT_URIS:-}",
    ]
    assert issuers == [
        f"{origin}/realms/cap-platform",
        "${CAP_DEMO_OIDC_BROWSER_ISSUERS:-}",
    ]
    import json

    realm = json.loads(COMPOSE["configs"]["keycloak-platform-realm"]["content"])
    (browser,) = (c for c in realm["clients"] if c["clientId"] == "command-center-web")
    assert f"{origin}/v1/session/callback" in browser["redirectUris"]
    assert origin in browser["webOrigins"]


def test_mlflow_lock_has_the_driver_sqlalchemy_picks_for_postgresql_urls() -> None:
    """MLFLOW_BACKEND_STORE_URI is ``postgresql://`` (stack.sh). SQLAlchemy 2.1 maps
    that scheme to the psycopg (3) dialect, 2.0 to psycopg2; the locked image must
    carry the driver the locked SQLAlchemy will import, or the server cannot start."""
    lock = (HERE / "mlflow" / "requirements.lock").read_text(encoding="utf-8")
    pins = dict(re.findall(r"^([a-z0-9][a-z0-9._-]*)==(\S+)", lock, re.MULTILINE))
    major, minor = (int(part) for part in pins["sqlalchemy"].split(".")[:2])
    driver = "psycopg" if (major, minor) >= (2, 1) else "psycopg2-binary"
    assert (
        driver in pins
    ), f"sqlalchemy {pins['sqlalchemy']} needs {driver} in the MLflow lock"


def test_long_running_services_are_never_awaited_for_completion() -> None:
    """A dependency on ``service_completed_successfully`` must name a one-shot job.
    A service with ``restart`` other than "no" (or a long-lived probe such as
    temporal-namespace, which ends in ``exec sleep infinity``) never completes, so
    the dependant would stay Created until the startup timeout."""
    offenders = []
    for name, service in SERVICES.items():
        for dependency, spec in (service.get("depends_on") or {}).items():
            if spec.get("condition") != "service_completed_successfully":
                continue
            target = SERVICES[dependency]
            command = " ".join(target.get("command") or [])
            if target.get("restart", "no") != "no" or "sleep infinity" in command:
                offenders.append(f"{name} -> {dependency}")
    assert offenders == []


def test_demo_role_provisioning_waits_for_the_identity_one_shot() -> None:
    """WP-SEC-002: demo-migrate and postgres-identities both ALTER cap_migrator and
    the automation roles; concurrent runs fail with "tuple concurrently updated"."""
    migrate = SERVICES["demo-migrate"]
    identities = SERVICES["postgres-identities"]
    assert migrate["depends_on"]["postgres-identities"]["condition"] == (
        "service_completed_successfully"
    )
    assert set(migrate["profiles"]) <= set(identities["profiles"])
