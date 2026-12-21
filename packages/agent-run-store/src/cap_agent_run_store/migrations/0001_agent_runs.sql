CREATE SCHEMA IF NOT EXISTS ai_intelligence;

CREATE TABLE IF NOT EXISTS ai_intelligence.agent_runs (
    agent_run_id UUID PRIMARY KEY,
    client_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_digest CHAR(64) NOT NULL,
    assertion_jti TEXT NOT NULL UNIQUE,
    world_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    correlation_id TEXT NOT NULL,
    causation_id TEXT,
    traceparent TEXT NOT NULL,
    actor_subject TEXT NOT NULL,
    actor_roles JSONB NOT NULL,
    policy_version TEXT NOT NULL,
    toolset_version TEXT NOT NULL,
    state TEXT NOT NULL,
    state_history JSONB NOT NULL,
    output JSONB,
    failure_code TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    UNIQUE (client_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS agent_runs_world_time_idx
    ON ai_intelligence.agent_runs (world_id, created_at DESC);
