#!/usr/bin/env bash
# WP-PLAT-001 — start/stop the platform runtime from infra/compose/compose.yaml.
# The same script runs in GitHub Actions (t1-integration) and on a developer or
# shared host with Docker, so both use identical images and settings.
#
# Usage: infra/compose/stack.sh up [PROFILE...]|down|reset|env|status|readiness|posture|logs|config [PROFILE]|smoke
#   up      create credentials if needed, start the profiles (default: infra) and
#           wait until every service is healthy; prints startup-to-healthy seconds
#   down    stop all services, keep data and credentials
#   reset   stop, delete all data volumes and credentials (fresh start next time)
#   env     print connection settings and credentials as KEY=VALUE lines
#   status  docker compose ps
#   readiness  live health per 05 edge out of DN-PLAT-INTEG (readiness.json, WP-PLAT-003)
#   posture    container posture of every created container (posture.py, WP-SEC-002)
#   logs    recent logs of all services
#   config  render the definition for a profile (validation, no containers)
#   smoke   REAL checks of the running infra layer (mfgctl smoke platform-infra)
#
# Credentials are generated per machine and kept outside the repository in
# ${CAP_PLATFORM_STATE_DIR:-~/.local/state/cap-platform} with mode 0600:
# credentials.env for this script, postgres.env, keycloak.env and s3.json read by Compose.
# They are never committed and printed only by `env`.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE=(docker compose)
# A caller may isolate the same canonical composition under a separate Compose
# project.  The normal platform path remains `cap-platform`; the demo wrapper
# uses `cap-demo` so its `reset` cannot remove another developer's volumes.
if [[ -n "${CAP_COMPOSE_PROJECT_NAME:-}" ]]; then
  COMPOSE+=(-p "${CAP_COMPOSE_PROJECT_NAME}")
fi
COMPOSE+=(-f "${HERE}/compose.yaml")
# WP-CICD-002: `python -m cap_release deploy` generates a digest-pinned override. With it
# the released services are pulled by digest and nothing is built on the host (02, CD).
if [[ -n "${CAP_COMPOSE_OVERRIDE:-}" ]]; then
  COMPOSE+=(-f "${CAP_COMPOSE_OVERRIDE}")
fi
STATE_DIR="${CAP_PLATFORM_STATE_DIR:-${HOME}/.local/state/cap-platform}"
export CAP_PLATFORM_STATE_DIR="${STATE_DIR}"
CREDENTIALS="${STATE_DIR}/credentials.env"
CAP_PG_PORT="${CAP_PG_PORT:-25432}"
CAP_NATS_PORT="${CAP_NATS_PORT:-24222}"
CAP_NATS_MON_PORT="${CAP_NATS_MON_PORT:-28222}"
CAP_VALKEY_PORT="${CAP_VALKEY_PORT:-26379}"
CAP_S3_PORT="${CAP_S3_PORT:-28333}"
CAP_SEAWEED_MASTER_PORT="${CAP_SEAWEED_MASTER_PORT:-29333}"
CAP_KEYCLOAK_PORT="${CAP_KEYCLOAK_PORT:-28080}"
CAP_TEMPORAL_PORT="${CAP_TEMPORAL_PORT:-27233}"
CAP_TEMPORAL_HTTP_PORT="${CAP_TEMPORAL_HTTP_PORT:-27243}"
CAP_TEMPORAL_NAMESPACE="${CAP_TEMPORAL_NAMESPACE:-cap}"
CAP_QDRANT_PORT="${CAP_QDRANT_PORT:-26333}"
CAP_QDRANT_GRPC_PORT="${CAP_QDRANT_GRPC_PORT:-26334}"
CAP_MLFLOW_PORT="${CAP_MLFLOW_PORT:-25000}"
CAP_CORE_PORT="${CAP_CORE_PORT:-28081}"
CAP_SIMULATOR_API_PORT="${CAP_SIMULATOR_API_PORT:-28085}"
CAP_AI_PORT="${CAP_AI_PORT:-28086}"
CAP_SCHEDULER_PORT="${CAP_SCHEDULER_PORT:-28088}"
CAP_VALIDATOR_PORT="${CAP_VALIDATOR_PORT:-28089}"
CAP_UI_PORT="${CAP_UI_PORT:-29080}"
CAP_INGRESS_PORT="${CAP_INGRESS_PORT:-29443}"
export CAP_PG_PORT CAP_NATS_PORT CAP_NATS_MON_PORT CAP_VALKEY_PORT CAP_S3_PORT \
  CAP_SEAWEED_MASTER_PORT CAP_KEYCLOAK_PORT CAP_TEMPORAL_PORT CAP_TEMPORAL_HTTP_PORT \
  CAP_TEMPORAL_NAMESPACE CAP_QDRANT_PORT CAP_QDRANT_GRPC_PORT CAP_MLFLOW_PORT \
  CAP_CORE_PORT CAP_SIMULATOR_API_PORT CAP_AI_PORT CAP_SCHEDULER_PORT CAP_VALIDATOR_PORT \
  CAP_UI_PORT CAP_INGRESS_PORT
PROFILES_ALL=(infra core vision ai planning platform full e2e)

secret() { printf 's'; od -An -N16 -tx1 /dev/urandom | tr -d ' \n'; }

SECRET_VARS=(CAP_POSTGRES_PASSWORD CAP_KEYCLOAK_ADMIN_PASSWORD CAP_S3_ADMIN_SECRET CAP_S3_WRITER_SECRET CAP_S3_READER_SECRET
  CAP_S3_MLFLOW_SECRET CAP_QDRANT_API_KEY CAP_KEYCLOAK_SMOKE_CLIENT_SECRET
  CAP_MIGRATION_PASSWORD CAP_CORE_RUNTIME_PASSWORD CAP_TWIN_RUNTIME_PASSWORD
  CAP_SIMULATOR_RUNTIME_PASSWORD CAP_DEMO_USER_PASSWORD
  CAP_VISION_RUNTIME_PASSWORD CAP_VISION_READER_PASSWORD
  CAP_AUTOMATION_RUNTIME_PASSWORD CAP_AUTOMATION_HISTORY_READER_PASSWORD
  CAP_AUTOMATION_APPROVAL_AUDIT_READER_PASSWORD
  CAP_TEMPORAL_DB_PASSWORD CAP_MLFLOW_DB_PASSWORD
  CAP_NATS_RELAY_PASSWORD CAP_NATS_TWIN_PASSWORD CAP_NATS_BFF_PASSWORD CAP_NATS_MONITOR_PASSWORD
  CAP_KEYCLOAK_TWIN_CLIENT_SECRET CAP_QDRANT_READ_API_KEY
  CAP_KEYCLOAK_AUTOMATION_DISPATCH_CLIENT_SECRET CAP_KEYCLOAK_AI_CLIENT_SECRET
  CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET
  CAP_KEYCLOAK_SCHEDULE_ACTIVATION_CLIENT_SECRET
  CAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_SECRET
  CAP_KEYCLOAK_SIMULATOR_HISTORY_CLIENT_SECRET
  CAP_KEYCLOAK_SIMULATOR_HISTORY_VISION_READER_CLIENT_SECRET
  CAP_KEYCLOAK_AUTOMATION_POLICY_READER_CLIENT_SECRET
  CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET
  CAP_KEYCLOAK_AI_VISION_READER_CLIENT_SECRET CAP_KEYCLOAK_SIMULATOR_HISTORY_CORE_LIFECYCLE_READER_CLIENT_SECRET
  CAP_KEYCLOAK_CORE_APPROVAL_CLIENT_SECRET
  CAP_RAG_MIGRATION_PASSWORD CAP_RAG_RUNTIME_PASSWORD
  CAP_AI_MIGRATION_PASSWORD CAP_AI_RUNTIME_PASSWORD
  CAP_HITL_MIGRATION_PASSWORD CAP_HITL_RUNTIME_PASSWORD
  CAP_SCHEDULER_MIGRATION_PASSWORD CAP_SCHEDULER_RUNTIME_PASSWORD
  CAP_ORACLE_DB_PASSWORD CAP_S3_ORACLE_SECRET CAP_NATS_EVALUATOR_PASSWORD)
# WP-OBJ-001: least-privilege S3 identities. Access keys are names, not secrets.
S3_ADMIN_KEY=cap-artifacts-admin
S3_WRITER_KEY=cap-artifacts-writer
S3_READER_KEY=cap-artifacts-reader
# WP-PLAT-003: MLflow reads, lists and writes only its own artifact bucket.
S3_MLFLOW_KEY=cap-mlflow
MLFLOW_BUCKET=cap-mlflow-artifacts
ARTIFACT_BUCKETS=(cap-artifacts-rc-b cap-artifacts-rc-c cap-artifacts-rc-d)
# WP-SEC-007 / FR-SEC-010: evaluator plane (Oracle store). Its identities are written
# only to the host's evaluator.env, never to a file Compose hands to a service.
S3_ORACLE_KEY=cap-oracle-evaluator
ORACLE_BUCKET=cap-oracle-eval

s3_actions() {  # s3_actions Read List Write -> "Read:b1","List:b1",... for every artifact bucket
  local out="" b a
  for b in "${ARTIFACT_BUCKETS[@]}"; do for a in "$@"; do out+="${out:+,}\"${a}:${b}\""; done; done
  printf '%s' "$out"
}

load_credentials() {
  if [[ -z "${CAP_POSTGRES_PASSWORD:-}" && -f "${CREDENTIALS}" ]]; then
    # shellcheck disable=SC1090
    source "${CREDENTIALS}"
  fi
  local var changed=0
  for var in "${SECRET_VARS[@]}"; do
    if [[ -z "${!var:-}" ]]; then
      printf -v "$var" '%s' "$(secret)"
      changed=1
    fi
  done
  # NATS 2.10's config parser resolves unquoted environment variables as NATS
  # literals. Prefix legacy hex-only passwords so digit-leading values cannot
  # be misparsed as numbers; the dependent service env files below are written
  # from the same updated credentials, and subsequent runs remain stable.
  for var in CAP_NATS_RELAY_PASSWORD CAP_NATS_TWIN_PASSWORD \
    CAP_NATS_BFF_PASSWORD CAP_NATS_MONITOR_PASSWORD; do
    if [[ "${!var}" =~ ^[0-9.] ]]; then
      printf -v "$var" 's%s' "${!var}"
      changed=1
    fi
  done
  if [[ $changed -eq 1 ]]; then
    mkdir -p "${STATE_DIR}"
    chmod 700 "${STATE_DIR}"
    ( umask 077
      for var in "${SECRET_VARS[@]}"; do printf '%s=%s\n' "$var" "${!var}"; done > "${CREDENTIALS}" )
    echo "credentials created or completed in ${CREDENTIALS}" >&2
  fi
  export "${SECRET_VARS[@]}"
  # Service files read by Compose (also by `mfgctl up`), regenerated each time.
  local s3_before=""
  [[ -f "${STATE_DIR}/s3.json" ]] && s3_before="$(cat "${STATE_DIR}/s3.json")"
  # WP-SEC-002: Twin -> Core facility-state query with a Keycloak client-credentials
  # token (service_clients.json). Issuer as reached on the platform network.
  local issuer="http://keycloak:8080/realms/cap-platform"
  local SERVICE_AUTH_VERIFIER="CAP_SERVICE_AUTH_ISSUER=${issuer}\nCAP_SERVICE_AUTH_JWKS_URL=${issuer}/protocol/openid-connect/certs\nCAP_SERVICE_AUTH_AUDIENCE=manufacturing-core\nCAP_SERVICE_AUTH_ALLOWED_CLIENTS=cap-twin,cap-automation-dispatch,cap-automation-schedule-activation,cap-simulator-history,cap-automation-policy-reader,cap-operations-bff,cap-simulator-history-core-lifecycle-reader,cap-ai-core-reader\n"
  local TWIN_CORE_CLIENT="CAP_CORE_TOKEN_URL=${issuer}/protocol/openid-connect/token\nCAP_CORE_CLIENT_ID=cap-twin\nCAP_CORE_CLIENT_SCOPE=core:facility-state:read\nCAP_CORE_EVENT_HISTORY_SCOPE=core:event-history:read\n"
  local TWIN_SCHEDULING_CORE_CLIENT="CAP_CORE_TOKEN_URL=${issuer}/protocol/openid-connect/token\nCAP_CORE_CLIENT_ID=cap-twin\n"
  local SIMULATOR_IDENTITY_CORE_CLIENT="CAP_CORE_IDENTITY_TOKEN_URL=${issuer}/protocol/openid-connect/token\nCAP_CORE_IDENTITY_CLIENT_ID=cap-simulator-history\nCAP_CORE_IDENTITY_SCOPE=core:simulator-identity:read\n"
  local SIMULATOR_HISTORY_FACTS_CORE_CLIENT="CAP_CORE_HISTORY_FACTS_TOKEN_URL=${issuer}/protocol/openid-connect/token\nCAP_CORE_HISTORY_FACTS_CLIENT_ID=cap-simulator-history-core-lifecycle-reader\nCAP_CORE_HISTORY_FACTS_SCOPE=core:simulator-history-lifecycle:read\n"
  ( umask 077
    printf 'POSTGRES_PASSWORD=%s\n' "${CAP_POSTGRES_PASSWORD}" > "${STATE_DIR}/postgres.env"
    # WP-SEC-002: the NATS server validates one user per client deployable; host
    # tooling (stack.sh env, AV scenarios) gets the read-only cap-monitor user.
    printf 'CAP_NATS_RELAY_PASSWORD=%s\nCAP_NATS_TWIN_PASSWORD=%s\nCAP_NATS_BFF_PASSWORD=%s\nCAP_NATS_MONITOR_PASSWORD=%s\nCAP_NATS_EVALUATOR_PASSWORD=%s\n' \
      "${CAP_NATS_RELAY_PASSWORD}" "${CAP_NATS_TWIN_PASSWORD}" "${CAP_NATS_BFF_PASSWORD}" "${CAP_NATS_MONITOR_PASSWORD}" \
      "${CAP_NATS_EVALUATOR_PASSWORD}" > "${STATE_DIR}/nats.env"
    printf 'CAP_NATS_USER=cap-monitor\nCAP_NATS_PASSWORD=%s\n' "${CAP_NATS_MONITOR_PASSWORD}" > "${STATE_DIR}/nats-host.env"
    # WP-SEC-002: the one-shot job that creates the per-service PostgreSQL roles.
    printf 'PGPASSWORD=%s\nCAP_TEMPORAL_DB_PASSWORD=%s\nCAP_MLFLOW_DB_PASSWORD=%s\nCAP_MIGRATION_PASSWORD=%s\nCAP_VISION_RUNTIME_PASSWORD=%s\nCAP_VISION_READER_PASSWORD=%s\nCAP_AUTOMATION_RUNTIME_PASSWORD=%s\nCAP_AUTOMATION_HISTORY_READER_PASSWORD=%s\nCAP_RAG_MIGRATION_PASSWORD=%s\nCAP_RAG_RUNTIME_PASSWORD=%s\nCAP_AI_MIGRATION_PASSWORD=%s\nCAP_AI_RUNTIME_PASSWORD=%s\nCAP_HITL_MIGRATION_PASSWORD=%s\nCAP_HITL_RUNTIME_PASSWORD=%s\nCAP_SCHEDULER_MIGRATION_PASSWORD=%s\nCAP_SCHEDULER_RUNTIME_PASSWORD=%s\nCAP_ORACLE_DB_PASSWORD=%s\n' \
      "${CAP_POSTGRES_PASSWORD}" "${CAP_TEMPORAL_DB_PASSWORD}" "${CAP_MLFLOW_DB_PASSWORD}" "${CAP_MIGRATION_PASSWORD}" "${CAP_VISION_RUNTIME_PASSWORD}" "${CAP_VISION_READER_PASSWORD}" "${CAP_AUTOMATION_RUNTIME_PASSWORD}" "${CAP_AUTOMATION_HISTORY_READER_PASSWORD}" "${CAP_RAG_MIGRATION_PASSWORD}" "${CAP_RAG_RUNTIME_PASSWORD}" "${CAP_AI_MIGRATION_PASSWORD}" "${CAP_AI_RUNTIME_PASSWORD}" "${CAP_HITL_MIGRATION_PASSWORD}" "${CAP_HITL_RUNTIME_PASSWORD}" "${CAP_SCHEDULER_MIGRATION_PASSWORD}" "${CAP_SCHEDULER_RUNTIME_PASSWORD}" "${CAP_ORACLE_DB_PASSWORD}" > "${STATE_DIR}/postgres-identities.env"
    # WP-SEC-007: the evaluator plane's own identities, for host-side evaluation tooling
    # only. No Compose service reads this file.
    printf 'CAP_ORACLE_PG_DSN=postgresql://cap_oracle:%s@127.0.0.1:%s/oracle\nCAP_ORACLE_S3_ENDPOINT=http://127.0.0.1:%s\nCAP_ORACLE_S3_ACCESS_KEY=%s\nCAP_ORACLE_S3_SECRET_KEY=%s\nCAP_ORACLE_S3_BUCKET=%s\nCAP_ORACLE_NATS_URL=nats://cap-evaluator:%s@127.0.0.1:%s\nCAP_ORACLE_SUBJECT_PREFIX=cap.oracle.\n' \
      "${CAP_ORACLE_DB_PASSWORD}" "${CAP_PG_PORT}" "${CAP_S3_PORT}" "${S3_ORACLE_KEY}" "${CAP_S3_ORACLE_SECRET}" "${ORACLE_BUCKET}" \
      "${CAP_NATS_EVALUATOR_PASSWORD}" "${CAP_NATS_PORT}" > "${STATE_DIR}/evaluator.env"
    printf 'CAP_PG_ADMIN_DSN=postgresql://cap:%s@postgres:5432/cap\nCAP_PG_HOST=postgres\nCAP_PG_DATABASE=cap\nCAP_MIGRATION_USER=cap_migrator\nCAP_MIGRATION_PASSWORD=%s\nCAP_CORE_RUNTIME_PASSWORD=%s\nCAP_TWIN_RUNTIME_PASSWORD=%s\nCAP_SIMULATOR_RUNTIME_PASSWORD=%s\nCAP_AUTOMATION_RUNTIME_PASSWORD=%s\nCAP_AUTOMATION_HISTORY_READER_PASSWORD=%s\nCAP_AUTOMATION_APPROVAL_AUDIT_READER_PASSWORD=%s\n' \
      "${CAP_POSTGRES_PASSWORD}" "${CAP_MIGRATION_PASSWORD}" "${CAP_CORE_RUNTIME_PASSWORD}" "${CAP_TWIN_RUNTIME_PASSWORD}" "${CAP_SIMULATOR_RUNTIME_PASSWORD}" "${CAP_AUTOMATION_RUNTIME_PASSWORD}" "${CAP_AUTOMATION_HISTORY_READER_PASSWORD}" "${CAP_AUTOMATION_APPROVAL_AUDIT_READER_PASSWORD}" > "${STATE_DIR}/demo-migrate.env"
    printf 'CAP_PG_HOST=postgres\nCAP_PG_DATABASE=cap\nCAP_MIGRATION_USER=cap_migrator\nCAP_MIGRATION_PASSWORD=%s\n' \
      "${CAP_MIGRATION_PASSWORD}" > "${STATE_DIR}/vision-migrate.env"
    printf 'CAP_AI_MIGRATION_DATABASE_URL=postgresql://cap_ai_migrator:%s@postgres:5432/cap\n' \
      "${CAP_AI_MIGRATION_PASSWORD}" > "${STATE_DIR}/ai-agent-run-migrate.env"
    printf 'CAP_HITL_MIGRATION_DATABASE_URL=postgresql://cap_hitl_migrator:%s@postgres:5432/cap\nCAP_HITL_RUNTIME_ROLE=cap_hitl_runtime\n' \
      "${CAP_HITL_MIGRATION_PASSWORD}" > "${STATE_DIR}/hitl-migrate.env"
    printf 'CAP_HITL_DATABASE_URL=postgresql://cap_hitl_runtime:%s@postgres:5432/cap\nCAP_KEYCLOAK_ISSUER=%s\nCAP_KEYCLOAK_JWKS_URL=%s/protocol/openid-connect/certs\nCAP_BFF_ACTOR_CONTEXT_PUBLIC_KEY_FILE=/run/cap/actor-context-public.pem\nCAP_HITL_CONTRACT_ROOT=/app/packages/approval-audit/contracts\n' \
      "${CAP_HITL_RUNTIME_PASSWORD}" "${issuer}" "${issuer}" > "${STATE_DIR}/hitl-approval.env"
    printf 'CAP_SCHEDULER_MIGRATION_DSN=postgresql://cap_scheduler_migrator:%s@postgres:5432/cap\nCAP_SCHEDULER_RUNTIME_ROLE=cap_scheduler_runtime\n' \
      "${CAP_SCHEDULER_MIGRATION_PASSWORD}" > "${STATE_DIR}/scheduler-migrate.env"
    printf 'CAP_SCHEDULER_DSN=postgresql://cap_scheduler_runtime:%s@postgres:5432/cap\nCAP_SCHEDULER_AUTH_ISSUER=%s\nCAP_SCHEDULER_AUTH_JWKS_URL=%s/protocol/openid-connect/certs\nCAP_SCHEDULER_AUTH_AUDIENCE=manufacturing-scheduler\n' \
      "${CAP_SCHEDULER_RUNTIME_PASSWORD}" "${issuer}" "${issuer}" > "${STATE_DIR}/manufacturing-scheduler.env"
    printf 'CAP_SCHEDULER_DSN=postgresql://cap_scheduler_runtime:%s@postgres:5432/cap\nCAP_SERVICE_AUTH_ISSUER=%s\nCAP_SERVICE_AUTH_JWKS_URL=%s/protocol/openid-connect/certs\nCAP_SERVICE_AUTH_AUDIENCE=schedule-validator\nCAP_SERVICE_AUTH_ALLOWED_CLIENTS=cap-core-schedule-activation-facts-reader,cap-automation-policy-reader\n' \
      "${CAP_SCHEDULER_RUNTIME_PASSWORD}" "${issuer}" "${issuer}" > "${STATE_DIR}/schedule-validator.env"
    printf 'CAP_VISION_DATABASE_URL=postgresql://cap_vision_reader:%s@postgres:5432/cap\nCAP_VISION_READ_ISSUER=%s\nCAP_VISION_READ_JWKS_URL=%s/protocol/openid-connect/certs\nCAP_VISION_READ_AUDIENCE=vision-service\nCAP_VISION_READ_CLIENT_ID=cap-simulator-history-vision-reader\nCAP_VISION_READ_ALLOWED_CLIENTS=cap-simulator-history-vision-reader,cap-ai-vision-reader\n' \
      "${CAP_VISION_READER_PASSWORD}" "${issuer}" "${issuer}" > "${STATE_DIR}/vision-query.env"
    printf 'CAP_AUTOMATION_HISTORY_DSN=postgresql://cap_automation_history_reader:%s@postgres:5432/cap\nCAP_AUTOMATION_HISTORY_ISSUER=%s\nCAP_AUTOMATION_HISTORY_JWKS_URL=%s/protocol/openid-connect/certs\nCAP_AUTOMATION_HISTORY_AUDIENCE=automation-service\nCAP_AUTOMATION_HISTORY_ALLOWED_CLIENTS=cap-operations-bff,cap-ai-intelligence\n' \
      "${CAP_AUTOMATION_HISTORY_READER_PASSWORD}" "${issuer}" "${issuer}" > "${STATE_DIR}/automation-history-api.env"
    printf 'CAP_AUTOMATION_HISTORY_DSN=postgresql://cap_automation_runtime:%s@postgres:5432/cap\nCAP_APPROVAL_AUDIT_DSN=postgresql://cap_automation_approval_audit_reader:%s@postgres:5432/cap\nCAP_TEMPORAL_ADDRESS=temporal:7233\nCAP_TEMPORAL_NAMESPACE=%s\nCAP_AUTOMATION_HISTORY_POLL_INTERVAL_SECONDS=5\n' \
      "${CAP_AUTOMATION_RUNTIME_PASSWORD}" "${CAP_AUTOMATION_APPROVAL_AUDIT_READER_PASSWORD}" "${CAP_TEMPORAL_NAMESPACE}" > "${STATE_DIR}/automation-history-worker.env"
    printf 'CAP_PG_HOST=postgres\nCAP_PG_USER=cap_core_runtime\nCAP_PG_PASSWORD=%s\nCAP_PG_DATABASE=cap\nCAP_WORLD_ID=DEMO-WORLD\nCAP_CORE_PERMISSIONS=core.lot.place_hold\n%bCAP_SCHEDULE_ACTIVATION_FACTS_TOKEN_URL=%s/protocol/openid-connect/token\nCAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_ID=cap-core-schedule-activation-facts-reader\nCAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_SECRET=%s\nCAP_SCHEDULE_ACTIVATION_FACTS_SCHEDULER_SCOPE=scheduler:dispatch-facts:read\nCAP_SCHEDULE_ACTIVATION_FACTS_VALIDATOR_SCOPE=validator:schedule-evidence:read\nCAP_SCHEDULE_ACTIVATION_FACTS_APPROVAL_SCOPE=hitl:approval:read\nCAP_SCHEDULE_ACTIVATION_FACTS_SIMULATOR_SCOPE=simulator:world-context:read\n' \
      "${CAP_CORE_RUNTIME_PASSWORD}" "${SERVICE_AUTH_VERIFIER}" "${issuer}" \
      "${CAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_SECRET}" > "${STATE_DIR}/demo-core.env"
    printf 'CAP_CORE_HITL_URL=http://hitl-approval:8087\nCAP_CORE_APPROVAL_TOKEN_URL=%s/protocol/openid-connect/token\nCAP_CORE_APPROVAL_CLIENT_ID=cap-core-approval\nCAP_CORE_APPROVAL_CLIENT_SECRET=%s\nCAP_SCHEDULE_ACTIVATION_SCHEDULER_URL=http://manufacturing-scheduler:8088\nCAP_SCHEDULE_ACTIVATION_VALIDATOR_URL=http://schedule-validator:8089\nCAP_SCHEDULE_ACTIVATION_HITL_URL=http://hitl-approval:8087\nCAP_SCHEDULE_ACTIVATION_SIMULATOR_URL=http://demo-simulator-api:8085\n' \
      "${issuer}" "${CAP_KEYCLOAK_CORE_APPROVAL_CLIENT_SECRET}" >> "${STATE_DIR}/demo-core.env"
    printf 'CAP_CORE_DSN=postgresql://cap_core_runtime:%s@postgres:5432/cap\n' \
      "${CAP_CORE_RUNTIME_PASSWORD}" > "${STATE_DIR}/demo-seed.env"
    printf 'CAP_SIMULATOR_DSN=postgresql://cap_simulator_runtime:%s@postgres:5432/cap\n%bCAP_CORE_IDENTITY_CLIENT_SECRET=%s\n%bCAP_CORE_HISTORY_FACTS_CLIENT_SECRET=%s\n' \
      "${CAP_SIMULATOR_RUNTIME_PASSWORD}" "${SIMULATOR_IDENTITY_CORE_CLIENT}" \
      "${CAP_KEYCLOAK_SIMULATOR_HISTORY_CLIENT_SECRET}" \
      "${SIMULATOR_HISTORY_FACTS_CORE_CLIENT}" \
      "${CAP_KEYCLOAK_SIMULATOR_HISTORY_CORE_LIFECYCLE_READER_CLIENT_SECRET}" > "${STATE_DIR}/demo-simulator-producer.env"
    printf 'CAP_PG_HOST=postgres\nCAP_PG_USER=cap_core_runtime\nCAP_PG_PASSWORD=%s\nCAP_PG_DATABASE=cap\nCAP_NATS_URL=nats://cap-relay:%s@nats:4222\nCAP_EVENT_STREAM=CAP_EVENTS\nCAP_EVENT_SUBJECT=cap.core.events\n' \
      "${CAP_CORE_RUNTIME_PASSWORD}" "${CAP_NATS_RELAY_PASSWORD}" > "${STATE_DIR}/demo-relay.env"
    printf 'CAP_PG_HOST=postgres\nCAP_PG_USER=cap_twin_runtime\nCAP_PG_PASSWORD=%s\nCAP_PG_DATABASE=cap\nCAP_CORE_URL=http://demo-core:8081\nCAP_CORE_PRIVATE_INTERNAL_HTTP=true\nCAP_NATS_URL=nats://cap-twin:%s@nats:4222\nCAP_WORLD_ID=DEMO-WORLD\nCAP_EVENT_STREAM=CAP_EVENTS\nCAP_EVENT_SUBJECT=cap.core.events\nCAP_TWIN_DURABLE=twin-primary\nCAP_TWIN_CONSUMER_SCOPE=twin-primary\n%bCAP_CORE_CLIENT_SECRET=%s\n' \
      "${CAP_TWIN_RUNTIME_PASSWORD}" "${CAP_NATS_TWIN_PASSWORD}" "${TWIN_CORE_CLIENT}" "${CAP_KEYCLOAK_TWIN_CLIENT_SECRET}" > "${STATE_DIR}/demo-twin.env"
    printf 'CAP_PG_HOST=postgres\nCAP_PG_USER=cap_twin_runtime\nCAP_PG_PASSWORD=%s\nCAP_PG_DATABASE=cap\nCAP_CORE_URL=http://demo-core:8081\nCAP_CORE_PRIVATE_INTERNAL_HTTP=true\n%bCAP_CORE_CLIENT_SECRET=%s\n' \
      "${CAP_TWIN_RUNTIME_PASSWORD}" "${TWIN_SCHEDULING_CORE_CLIENT}" "${CAP_KEYCLOAK_TWIN_CLIENT_SECRET}" > "${STATE_DIR}/demo-twin-api.env"
    printf 'CAP_SIMULATOR_DSN=postgresql://cap_simulator_runtime:%s@postgres:5432/cap\nCAP_SERVICE_AUTH_ISSUER=%s\nCAP_SERVICE_AUTH_JWKS_URL=%s/protocol/openid-connect/certs\nCAP_SERVICE_AUTH_AUDIENCE=manufacturing-simulator\nCAP_SERVICE_AUTH_ALLOWED_CLIENTS=cap-ai-intelligence,cap-core-schedule-activation-facts-reader\n' \
      "${CAP_SIMULATOR_RUNTIME_PASSWORD}" "${issuer}" "${issuer}" > "${STATE_DIR}/demo-simulator-api.env"
    printf 'CAP_AI_DATABASE_URL=postgresql://cap_ai_runtime:%s@postgres:5432/cap\nCAP_KEYCLOAK_ISSUER=%s\nCAP_KEYCLOAK_JWKS_URL=%s/protocol/openid-connect/certs\nCAP_SERVICE_AUTH_TOKEN_URL=%s/protocol/openid-connect/token\nCAP_BFF_ACTOR_CONTEXT_PUBLIC_KEY_FILE=/run/cap/actor-context-public.pem\nCAP_AI_CORE_BASE_URL=http://demo-core:8081\nCAP_AI_TWIN_BASE_URL=http://demo-twin-api:8083\nCAP_AI_SIMULATOR_BASE_URL=http://demo-simulator-api:8085\nCAP_QDRANT_URL=http://qdrant:6333\nCAP_QDRANT_READ_API_KEY=%s\nCAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET=%s\nCAP_KEYCLOAK_AI_CLIENT_SECRET=%s\nCAP_AI_RCA_ENABLED=false\n' \
      "${CAP_AI_RUNTIME_PASSWORD}" "${issuer}" "${issuer}" "${issuer}" "${CAP_QDRANT_READ_API_KEY}" "${CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET}" "${CAP_KEYCLOAK_AI_CLIENT_SECRET}" > "${STATE_DIR}/ai-intelligence.env"
    printf 'CAP_PG_HOST=postgres\nCAP_PG_USER=cap_twin_runtime\nCAP_PG_PASSWORD=%s\nCAP_PG_DATABASE=cap\nCAP_WORLD_ID=DEMO-WORLD\nCAP_NATS_URL=nats://cap-bff:%s@nats:4222\nCAP_SIMULATOR_DSN=postgresql://cap_simulator_runtime:%s@postgres:5432/cap\n' \
      "${CAP_TWIN_RUNTIME_PASSWORD}" "${CAP_NATS_BFF_PASSWORD}" "${CAP_SIMULATOR_RUNTIME_PASSWORD}" > "${STATE_DIR}/demo-bff.env"
    printf 'OPERATIONS_BFF_CORE_URL=http://demo-core:8081\nOPERATIONS_BFF_CORE_WORLD_ID=DEMO-WORLD\nOPERATIONS_BFF_CORE_TOKEN_URL=%s/protocol/openid-connect/token\nOPERATIONS_BFF_CORE_CLIENT_ID=cap-operations-bff\nOPERATIONS_BFF_CORE_SCOPE=core:order-query:read\nOPERATIONS_BFF_CORE_CLIENT_SECRET=%s\nCAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET=%s\nOPERATIONS_BFF_AI_URL=http://ai-intelligence:8086\nOPERATIONS_BFF_AUTOMATION_HISTORY_URL=http://automation-history-api:8086\nCAP_SIMULATOR_URL=http://demo-simulator-api:8085\nCAP_VISION_QUERY_URL=http://vision-observation-query:8084\nOPERATIONS_BFF_HITL_URL=http://hitl-approval:8087\nOPERATIONS_BFF_HITL_WORLD_ID=DEMO-WORLD\nOPERATIONS_BFF_HITL_RUN_ID=run-c35-primary\nOPERATIONS_BFF_HITL_BRANCH_ID=main\nCAP_SCHEDULER_URL=http://manufacturing-scheduler:8088\nCAP_VALIDATOR_URL=http://schedule-validator:8089\nCAP_KEYCLOAK_TOKEN_URL=%s/protocol/openid-connect/token\nCAP_SCHEDULE_ACTIVATION_CLIENT_ID=cap-automation-schedule-activation\nCAP_SCHEDULE_ACTIVATION_CLIENT_SECRET=%s\nCAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_ID=cap-core-schedule-activation-facts-reader\nCAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_SECRET=%s\n' \
      "${issuer}" "${CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET}" "${CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET}" "${issuer}" "${CAP_KEYCLOAK_SCHEDULE_ACTIVATION_CLIENT_SECRET}" "${CAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_SECRET}" >> "${STATE_DIR}/demo-bff.env"
    # WP-PLAT-003: the platform realm's smoke-client secret, resolved by Keycloak on import.
    printf 'KC_BOOTSTRAP_ADMIN_PASSWORD=%s\nCAP_KEYCLOAK_SMOKE_CLIENT_SECRET=%s\nCAP_KEYCLOAK_AUTOMATION_DISPATCH_CLIENT_SECRET=%s\nCAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET=%s\nCAP_KEYCLOAK_SIMULATOR_HISTORY_VISION_READER_CLIENT_SECRET=%s\nCAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_SECRET=%s\nCAP_KEYCLOAK_SCHEDULE_ACTIVATION_CLIENT_SECRET=%s\nCAP_KEYCLOAK_SIMULATOR_HISTORY_CLIENT_SECRET=%s\nCAP_KEYCLOAK_AUTOMATION_POLICY_READER_CLIENT_SECRET=%s\nCAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET=%s\nCAP_KEYCLOAK_AI_VISION_READER_CLIENT_SECRET=%s\nCAP_KEYCLOAK_SIMULATOR_HISTORY_CORE_LIFECYCLE_READER_CLIENT_SECRET=%s\nCAP_KEYCLOAK_CORE_APPROVAL_CLIENT_SECRET=%s\n' \
      "${CAP_KEYCLOAK_ADMIN_PASSWORD}" "${CAP_KEYCLOAK_SMOKE_CLIENT_SECRET}" \
      "${CAP_KEYCLOAK_AUTOMATION_DISPATCH_CLIENT_SECRET}" \
      "${CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET}" \
      "${CAP_KEYCLOAK_SIMULATOR_HISTORY_VISION_READER_CLIENT_SECRET}" \
      "${CAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_SECRET}" \
      "${CAP_KEYCLOAK_SCHEDULE_ACTIVATION_CLIENT_SECRET}" \
      "${CAP_KEYCLOAK_SIMULATOR_HISTORY_CLIENT_SECRET}" \
      "${CAP_KEYCLOAK_AUTOMATION_POLICY_READER_CLIENT_SECRET}" \
      "${CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET}" \
      "${CAP_KEYCLOAK_AI_VISION_READER_CLIENT_SECRET}" \
      "${CAP_KEYCLOAK_SIMULATOR_HISTORY_CORE_LIFECYCLE_READER_CLIENT_SECRET}" \
      "${CAP_KEYCLOAK_CORE_APPROVAL_CLIENT_SECRET}" > "${STATE_DIR}/keycloak.env"
    printf 'CAP_DEMO_USER_PASSWORD=%s\n' "${CAP_DEMO_USER_PASSWORD}" >> "${STATE_DIR}/keycloak.env"
    # WP-PLAT-003: Temporal server (POSTGRES_PWD) and its schema job (SQL_PASSWORD),
    # both as the cap_temporal role (WP-SEC-002).
    printf 'POSTGRES_PWD=%s\nSQL_PASSWORD=%s\n' "${CAP_TEMPORAL_DB_PASSWORD}" "${CAP_TEMPORAL_DB_PASSWORD}" > "${STATE_DIR}/temporal.env"
    # WP-SEC-002: Qdrant validates two keys. The API key may index and rebuild (RAG
    # projection writer); the read-only key can only read and search (retrieval).
    printf 'QDRANT__SERVICE__API_KEY=%s\nQDRANT__SERVICE__READ_ONLY_API_KEY=%s\n' \
      "${CAP_QDRANT_API_KEY}" "${CAP_QDRANT_READ_API_KEY}" > "${STATE_DIR}/qdrant.env"
    # MLflow: only the one-shot init job sees the S3 admin identity (bucket creation);
    # the server gets its own database role (WP-SEC-002) and its bucket-scoped identity.
    printf 'CAP_S3_ADMIN_ACCESS_KEY=%s\nCAP_S3_ADMIN_SECRET_KEY=%s\n' \
      "${S3_ADMIN_KEY}" "${CAP_S3_ADMIN_SECRET}" > "${STATE_DIR}/mlflow-init.env"
    printf 'MLFLOW_BACKEND_STORE_URI=postgresql://cap_mlflow:%s@postgres:5432/mlflow\nAWS_ACCESS_KEY_ID=%s\nAWS_SECRET_ACCESS_KEY=%s\n' \
      "${CAP_MLFLOW_DB_PASSWORD}" "${S3_MLFLOW_KEY}" "${CAP_S3_MLFLOW_SECRET}" > "${STATE_DIR}/mlflow.env"
    # SeaweedFS S3 identities: with any identity defined, anonymous access is denied.
    # admin creates buckets; writer reads, lists and writes artifacts; reader only reads
    # (it signs the short-lived read capabilities). Mounted read-only into the container.
    printf '{"identities": [%s, %s, %s, %s, %s]}\n' \
      "{\"name\": \"${S3_ADMIN_KEY}\", \"credentials\": [{\"accessKey\": \"${S3_ADMIN_KEY}\", \"secretKey\": \"${CAP_S3_ADMIN_SECRET}\"}], \"actions\": [\"Admin\", \"Read\", \"List\", \"Write\"]}" \
      "{\"name\": \"${S3_WRITER_KEY}\", \"credentials\": [{\"accessKey\": \"${S3_WRITER_KEY}\", \"secretKey\": \"${CAP_S3_WRITER_SECRET}\"}], \"actions\": [$(s3_actions Read List Write)]}" \
      "{\"name\": \"${S3_READER_KEY}\", \"credentials\": [{\"accessKey\": \"${S3_READER_KEY}\", \"secretKey\": \"${CAP_S3_READER_SECRET}\"}], \"actions\": [$(s3_actions Read)]}" \
      "{\"name\": \"${S3_MLFLOW_KEY}\", \"credentials\": [{\"accessKey\": \"${S3_MLFLOW_KEY}\", \"secretKey\": \"${CAP_S3_MLFLOW_SECRET}\"}], \"actions\": [\"Read:${MLFLOW_BUCKET}\", \"List:${MLFLOW_BUCKET}\", \"Write:${MLFLOW_BUCKET}\"]}" \
      "{\"name\": \"${S3_ORACLE_KEY}\", \"credentials\": [{\"accessKey\": \"${S3_ORACLE_KEY}\", \"secretKey\": \"${CAP_S3_ORACLE_SECRET}\"}], \"actions\": [\"Admin:${ORACLE_BUCKET}\", \"Read:${ORACLE_BUCKET}\", \"List:${ORACLE_BUCKET}\", \"Write:${ORACLE_BUCKET}\"]}" \
      > "${STATE_DIR}/s3.json" )
  if [[ ! -f "${STATE_DIR}/actor-context-public.pem" ]]; then
    ( umask 077
      openssl genpkey -algorithm Ed25519 -out "${STATE_DIR}/actor-context-private.pem"
    )
    openssl pkey -in "${STATE_DIR}/actor-context-private.pem" -pubout -out "${STATE_DIR}/actor-context-public.pem"
    chmod 644 "${STATE_DIR}/actor-context-public.pem"
  fi
  # SeaweedFS reads s3.json only when it starts: an identity added here (WP-PLAT-003:
  # cap-mlflow) would stay unknown to a running gateway until it restarts.
  S3_IDENTITIES_CHANGED=0
  [[ -n "${s3_before}" && "${s3_before}" != "$(cat "${STATE_DIR}/s3.json")" ]] && S3_IDENTITIES_CHANGED=1
  return 0
}

mask_in_ci() {
  if [[ "${GITHUB_ACTIONS:-}" == "true" ]]; then
    local var
    for var in "${SECRET_VARS[@]}"; do echo "::add-mask::${!var}"; done
  fi
}

check_profiles() {
  local p known
  for p in "$@"; do
    known=0
    for k in "${PROFILES_ALL[@]}"; do [[ "$p" == "$k" ]] && known=1; done
    if [[ $known -eq 0 ]]; then
      echo "unknown profile '${p}'; known: ${PROFILES_ALL[*]}" >&2
      exit 2
    fi
  done
}

profile_args() {
  local p
  for p in "$@"; do printf -- '--profile\n%s\n' "$p"; done
}

case "${1:-}" in
  up)
    shift
    profiles=("$@")
    [[ $# -eq 0 ]] && profiles=(infra)
    check_profiles "${profiles[@]}"
    load_credentials
    mask_in_ci
    mapfile -t args < <(profile_args "${profiles[@]}")
    "${COMPOSE[@]}" "${args[@]}" pull --quiet --ignore-buildable
    if [[ -z "${CAP_COMPOSE_OVERRIDE:-}" ]]; then
      "${COMPOSE[@]}" "${args[@]}" build --quiet
    fi
    if [[ ${S3_IDENTITIES_CHANGED} -eq 1 && -n "$("${COMPOSE[@]}" "${args[@]}" ps -q seaweedfs)" ]]; then
      echo "S3 identities changed: restarting seaweedfs" >&2
      "${COMPOSE[@]}" "${args[@]}" restart seaweedfs
    fi
    # Start identity infrastructure first. Service-account clients and their
    # capability scopes are reconciled against the live realm before dependent
    # workers (notably Twin's immediate snapshot reconciliation) are started.
    # Running the reconciler only after the whole profile is healthy creates a
    # startup cycle: Twin needs its token to become healthy, while the client
    # previously was not created until after that health wait completed.
    started=$(date +%s)
    if ! "${COMPOSE[@]}" "${args[@]}" up keycloak --detach --wait --wait-timeout 660; then
      "${COMPOSE[@]}" "${args[@]}" ps >&2 || true
      "${COMPOSE[@]}" "${args[@]}" logs --tail 60 keycloak >&2 || true
      echo "ERROR: Keycloak did not become healthy" >&2
      exit 1
    fi
    # WP-SEC-002: capability scopes and service-account clients (service_clients.json)
    # cannot ride the realm import; reconcile them on the live realm and read back.
    python3 "${HERE}/keycloak_service_clients.py"
    if ! "${COMPOSE[@]}" "${args[@]}" up --detach --wait --wait-timeout 660; then
      "${COMPOSE[@]}" "${args[@]}" ps >&2 || true
      "${COMPOSE[@]}" "${args[@]}" logs --tail 60 >&2 || true
      echo "ERROR: profile(s) ${profiles[*]} did not become healthy" >&2
      exit 1
    fi
    echo "profiles ${profiles[*]} healthy in $(( $(date +%s) - started )) s (images pre-pulled)"
    # WP-SEC-001: an existing realm is never re-imported; add the browser origins
    # the definition declares (TLS ingress) to its live client.
    if "${COMPOSE[@]}" "${args[@]}" config --services | grep -qx ingress; then
      "${COMPOSE[@]}" "${args[@]}" config --format json | python3 "${HERE}/keycloak_clients.py"
    fi
    "${COMPOSE[@]}" "${args[@]}" images
    ;;
  down)
    load_credentials
    mapfile -t args < <(profile_args "${PROFILES_ALL[@]}")
    "${COMPOSE[@]}" "${args[@]}" down
    ;;
  reset)
    load_credentials
    mapfile -t args < <(profile_args "${PROFILES_ALL[@]}")
    "${COMPOSE[@]}" "${args[@]}" down --volumes
    rm -f "${CREDENTIALS}"
    echo "platform data volumes and credentials removed"
    ;;
  env)
    load_credentials
    echo "CAP_PG_DSN=postgresql://cap:${CAP_POSTGRES_PASSWORD}@127.0.0.1:${CAP_PG_PORT}/cap"
    echo "CAP_NATS_URL=nats://cap-monitor:${CAP_NATS_MONITOR_PASSWORD}@127.0.0.1:${CAP_NATS_PORT}"  # read-only
    echo "CAP_NATS_MONITOR_URL=http://127.0.0.1:${CAP_NATS_MON_PORT}"
    echo "CAP_VALKEY_URL=redis://127.0.0.1:${CAP_VALKEY_PORT}/0"
    echo "CAP_S3_ENDPOINT=http://127.0.0.1:${CAP_S3_PORT}"
    echo "CAP_S3_ACCESS_KEY=${S3_WRITER_KEY}"
    echo "CAP_S3_SECRET_KEY=${CAP_S3_WRITER_SECRET}"
    echo "CAP_S3_ADMIN_ACCESS_KEY=${S3_ADMIN_KEY}"
    echo "CAP_S3_ADMIN_SECRET_KEY=${CAP_S3_ADMIN_SECRET}"
    echo "CAP_S3_READER_ACCESS_KEY=${S3_READER_KEY}"
    echo "CAP_S3_READER_SECRET_KEY=${CAP_S3_READER_SECRET}"
    echo "CAP_SEAWEED_MASTER_URL=http://127.0.0.1:${CAP_SEAWEED_MASTER_PORT}"
    echo "CAP_KEYCLOAK_URL=http://127.0.0.1:${CAP_KEYCLOAK_PORT}"
    echo "CAP_KEYCLOAK_ADMIN_USER=cap-admin"
    echo "CAP_KEYCLOAK_ADMIN_PASSWORD=${CAP_KEYCLOAK_ADMIN_PASSWORD}"
    echo "CAP_KEYCLOAK_REALM=cap-platform"
    echo "CAP_KEYCLOAK_SMOKE_CLIENT_ID=cap-platform-smoke"
    echo "CAP_KEYCLOAK_SMOKE_CLIENT_SECRET=${CAP_KEYCLOAK_SMOKE_CLIENT_SECRET}"
    echo "CAP_KEYCLOAK_TWIN_CLIENT_ID=cap-twin"
    echo "CAP_KEYCLOAK_TWIN_CLIENT_SECRET=${CAP_KEYCLOAK_TWIN_CLIENT_SECRET}"
    echo "CAP_KEYCLOAK_AUTOMATION_DISPATCH_CLIENT_ID=cap-automation-dispatch"
    echo "CAP_KEYCLOAK_AUTOMATION_DISPATCH_CLIENT_SECRET=${CAP_KEYCLOAK_AUTOMATION_DISPATCH_CLIENT_SECRET}"
    echo "CAP_KEYCLOAK_AI_CLIENT_ID=cap-ai-intelligence"
    echo "CAP_KEYCLOAK_AI_CLIENT_SECRET=${CAP_KEYCLOAK_AI_CLIENT_SECRET}"
    echo "CAP_KEYCLOAK_AI_CORE_READER_CLIENT_ID=cap-ai-core-reader"
    echo "CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET=${CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET}"
    echo "CAP_KEYCLOAK_SIMULATOR_HISTORY_VISION_READER_CLIENT_ID=cap-simulator-history-vision-reader"
    echo "CAP_KEYCLOAK_SIMULATOR_HISTORY_VISION_READER_CLIENT_SECRET=${CAP_KEYCLOAK_SIMULATOR_HISTORY_VISION_READER_CLIENT_SECRET}"
    echo "CAP_KEYCLOAK_SIMULATOR_HISTORY_CORE_LIFECYCLE_READER_CLIENT_SECRET=${CAP_KEYCLOAK_SIMULATOR_HISTORY_CORE_LIFECYCLE_READER_CLIENT_SECRET}"
    echo "CAP_KEYCLOAK_AI_VISION_READER_CLIENT_ID=cap-ai-vision-reader"
    echo "CAP_KEYCLOAK_AI_VISION_READER_CLIENT_SECRET=${CAP_KEYCLOAK_AI_VISION_READER_CLIENT_SECRET}"
    echo "CAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_ID=cap-core-schedule-activation-facts-reader"
    echo "CAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_SECRET=${CAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_SECRET}"
    echo "CAP_KEYCLOAK_CORE_APPROVAL_CLIENT_ID=cap-core-approval"
    echo "CAP_KEYCLOAK_CORE_APPROVAL_CLIENT_SECRET=${CAP_KEYCLOAK_CORE_APPROVAL_CLIENT_SECRET}"
    echo "CAP_KEYCLOAK_SCHEDULE_ACTIVATION_CLIENT_ID=cap-automation-schedule-activation"
    echo "CAP_KEYCLOAK_SCHEDULE_ACTIVATION_CLIENT_SECRET=${CAP_KEYCLOAK_SCHEDULE_ACTIVATION_CLIENT_SECRET}"
    echo "CAP_KEYCLOAK_SIMULATOR_HISTORY_CLIENT_ID=cap-simulator-history"
    echo "CAP_KEYCLOAK_SIMULATOR_HISTORY_CLIENT_SECRET=${CAP_KEYCLOAK_SIMULATOR_HISTORY_CLIENT_SECRET}"
    echo "CAP_KEYCLOAK_AUTOMATION_POLICY_READER_CLIENT_ID=cap-automation-policy-reader"
    echo "CAP_KEYCLOAK_AUTOMATION_POLICY_READER_CLIENT_SECRET=${CAP_KEYCLOAK_AUTOMATION_POLICY_READER_CLIENT_SECRET}"
    echo "CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_ID=cap-operations-bff"
    echo "CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET=${CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET}"
    echo "CAP_AUTOMATION_POLICY_READER_TOKEN_URL=http://keycloak:8080/realms/cap-platform/protocol/openid-connect/token"
    echo "CAP_AUTOMATION_POLICY_READER_CORE_SCOPE=core:dispatch-policy-facts:read"
    echo "CAP_AUTOMATION_POLICY_READER_SCHEDULER_SCOPE=scheduler:dispatch-facts:read"
    echo "CAP_AUTOMATION_POLICY_READER_VALIDATOR_SCOPE=validator:schedule-evidence:read"
    echo "CAP_AUTOMATION_POLICY_READER_SIMULATOR_SCOPE=simulator:physical-state:read"
    echo "CAP_CORE_URL=http://127.0.0.1:${CAP_CORE_PORT}"
    echo "CAP_AUTOMATION_CORE_TOKEN_URL=http://keycloak:8080/realms/cap-platform/protocol/openid-connect/token"
    echo "CAP_AUTOMATION_CORE_CLIENT_ID=cap-automation-dispatch"
    echo "CAP_AUTOMATION_CORE_CLIENT_SCOPE=core:lot:dispatch"
    echo "CAP_AUTOMATION_CORE_CLIENT_SECRET=${CAP_KEYCLOAK_AUTOMATION_DISPATCH_CLIENT_SECRET}"
    echo "CAP_SCHEDULE_ACTIVATION_CORE_TOKEN_URL=http://keycloak:8080/realms/cap-platform/protocol/openid-connect/token"
    echo "CAP_SCHEDULE_ACTIVATION_CORE_CLIENT_ID=cap-automation-schedule-activation"
    echo "CAP_SCHEDULE_ACTIVATION_CORE_CLIENT_SCOPE=core:schedule:activate"
    echo "CAP_SCHEDULE_ACTIVATION_CORE_CLIENT_SECRET=${CAP_KEYCLOAK_SCHEDULE_ACTIVATION_CLIENT_SECRET}"
    echo "CAP_SIMULATOR_IDENTITY_TOKEN_URL=http://keycloak:8080/realms/cap-platform/protocol/openid-connect/token"
    echo "CAP_SIMULATOR_IDENTITY_CLIENT_ID=cap-simulator-history"
    echo "CAP_SIMULATOR_IDENTITY_SCOPE=core:simulator-identity:read"
    echo "CAP_SIMULATOR_IDENTITY_CLIENT_SECRET=${CAP_KEYCLOAK_SIMULATOR_HISTORY_CLIENT_SECRET}"
    echo "CAP_TEMPORAL_ADDRESS=127.0.0.1:${CAP_TEMPORAL_PORT}"
    echo "CAP_TEMPORAL_HTTP_URL=http://127.0.0.1:${CAP_TEMPORAL_HTTP_PORT}"
    echo "CAP_TEMPORAL_NAMESPACE=${CAP_TEMPORAL_NAMESPACE}"
    echo "CAP_QDRANT_URL=http://127.0.0.1:${CAP_QDRANT_PORT}"
    echo "CAP_QDRANT_API_KEY=${CAP_QDRANT_API_KEY}"
    echo "CAP_QDRANT_READ_API_KEY=${CAP_QDRANT_READ_API_KEY}"
    # WP-SEC-002: RAG corpus registry (cap_rag_corpus_registry). The migration role
    # owns only the `rag` schema; the runtime role is a separate, non-inheriting login.
    echo "CAP_RAG_MIGRATION_DSN=postgresql://cap_rag_migrator:${CAP_RAG_MIGRATION_PASSWORD}@127.0.0.1:${CAP_PG_PORT}/cap"
    echo "CAP_RAG_RUNTIME_ROLE=cap_rag_runtime"
    echo "CAP_RAG_RUNTIME_DSN=postgresql://cap_rag_runtime:${CAP_RAG_RUNTIME_PASSWORD}@127.0.0.1:${CAP_PG_PORT}/cap"
    echo "CAP_MLFLOW_URL=http://127.0.0.1:${CAP_MLFLOW_PORT}"
    ;;
  status)
    load_credentials
    mapfile -t args < <(profile_args "${PROFILES_ALL[@]}")
    "${COMPOSE[@]}" "${args[@]}" ps
    ;;
  posture)
    load_credentials
    mapfile -t args < <(profile_args "${PROFILES_ALL[@]}")
    mapfile -t ids < <("${COMPOSE[@]}" "${args[@]}" ps -aq)
    if [[ ${#ids[@]} -eq 0 ]]; then
      echo "posture: no containers in this project" >&2
      exit 1
    fi
    docker inspect "${ids[@]}" | python3 "${HERE}/posture.py"
    ;;
  readiness)
    load_credentials
    python3 "${HERE}/readiness.py"
    ;;
  logs)
    load_credentials
    mapfile -t args < <(profile_args "${PROFILES_ALL[@]}")
    "${COMPOSE[@]}" "${args[@]}" logs --tail 200
    ;;
  config)
    profile="${2:-infra}"
    check_profiles "${profile}"
    "${COMPOSE[@]}" --profile "${profile}" config --quiet
    echo "profile ${profile} renders"
    ;;
  smoke)
    load_credentials
    eval "$("${HERE}/stack.sh" env | sed 's/^/export /')"
    cd "${HERE}/../.."
    PYTHONPATH="ci:ci/scripts${PYTHONPATH:+:${PYTHONPATH}}" uv run --project ci --locked \
      python -m pytest infra/compose/tests -m integration -q -p pytest_quarantine
    ;;
  *)
    echo "usage: $0 up [PROFILE...]|down|reset|env|status|readiness|logs|config [PROFILE]|smoke" >&2
    exit 2
    ;;
esac
