CREATE SCHEMA IF NOT EXISTS scheduler;

CREATE TABLE IF NOT EXISTS scheduler.scheduler_schema_migration (
    version TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    runtime_role TEXT NOT NULL,
    reader_role TEXT,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scheduler.candidate_recovery_plan (
    world_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    plan_digest TEXT NOT NULL,
    incident_id TEXT NOT NULL,
    source_snapshot_revision TEXT NOT NULL,
    source_revision TEXT NOT NULL,
    recommended_candidate_id TEXT NOT NULL,
    authority TEXT NOT NULL CHECK (authority = 'CANDIDATE_ONLY'),
    generated_at TIMESTAMPTZ NOT NULL,
    valid_until TIMESTAMPTZ NOT NULL,
    plan_wire_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (world_id, run_id, branch_id, plan_id, plan_digest)
);

CREATE TABLE IF NOT EXISTS scheduler.candidate_dispatch_fact (
    schedule_id TEXT NOT NULL,
    schedule_revision TEXT NOT NULL,
    proposal_id TEXT NOT NULL,
    proposal_revision TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    plan_digest TEXT NOT NULL,
    world_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    source_revision TEXT NOT NULL,
    lot_id TEXT NOT NULL,
    lot_revision TEXT NOT NULL,
    route_id TEXT NOT NULL,
    route_revision TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    operation_revision TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    producer_id TEXT NOT NULL CHECK (producer_id = 'manufacturing-scheduler'),
    generated_at TIMESTAMPTZ NOT NULL,
    valid_until TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (world_id, proposal_id, proposal_revision, plan_id, plan_digest, lot_id)
);

CREATE INDEX IF NOT EXISTS idx_scheduler_dispatch_fact_lookup
    ON scheduler.candidate_dispatch_fact (world_id, plan_id, plan_digest, lot_id);
