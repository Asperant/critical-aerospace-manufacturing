CREATE TABLE core.active_schedule_current (
    world_id text PRIMARY KEY CHECK (world_id ~ '\S'),
    activation_id uuid NOT NULL UNIQUE,
    schedule_id text NOT NULL CHECK (schedule_id ~ '\S'),
    schedule_revision text NOT NULL CHECK (schedule_revision ~ '\S'),
    proposal_id text NOT NULL CHECK (proposal_id ~ '\S'),
    run_id text NOT NULL CHECK (run_id ~ '\S'),
    branch_id text NOT NULL CHECK (branch_id ~ '\S'),
    source_revision text NOT NULL CHECK (source_revision ~ '\S'),
    source_digest text NOT NULL CHECK (source_digest ~ '^sha256:[0-9a-f]{64}$'),
    validator_evidence_id text NOT NULL CHECK (validator_evidence_id ~ '\S'),
    validator_evidence_digest text NOT NULL CHECK (validator_evidence_digest ~ '^sha256:[0-9a-f]{64}$'),
    approval_id text NOT NULL CHECK (approval_id ~ '\S'),
    approver_id text NOT NULL CHECK (approver_id ~ '\S'),
    policy_revision text NOT NULL CHECK (policy_revision ~ '\S'),
    activated_at timestamptz NOT NULL,
    status text NOT NULL CHECK (status IN ('ACTIVE', 'INVALIDATED', 'SUPERSEDED')),
    invalidated_at timestamptz,
    invalidation_reason text CHECK (invalidation_reason IS NULL OR invalidation_reason ~ '\S'),
    current_source_revision text CHECK (current_source_revision IS NULL OR current_source_revision ~ '\S'),
    CHECK ((status = 'ACTIVE' AND invalidated_at IS NULL AND invalidation_reason IS NULL)
        OR (status <> 'ACTIVE' AND invalidated_at IS NOT NULL AND invalidation_reason IS NOT NULL))
);

CREATE TABLE core.schedule_activation_history (
    history_id uuid PRIMARY KEY,
    activation_id uuid NOT NULL,
    idempotency_key text CHECK (idempotency_key IS NULL OR idempotency_key ~ '\S'),
    event_type text NOT NULL CHECK (event_type IN ('ACTIVATED', 'INVALIDATED', 'SUPERSEDED')),
    world_id text NOT NULL CHECK (world_id ~ '\S'),
    schedule_id text NOT NULL CHECK (schedule_id ~ '\S'),
    schedule_revision text NOT NULL CHECK (schedule_revision ~ '\S'),
    source_revision text NOT NULL CHECK (source_revision ~ '\S'),
    current_source_revision text CHECK (current_source_revision IS NULL OR current_source_revision ~ '\S'),
    detail text CHECK (detail IS NULL OR detail ~ '\S'),
    recorded_at timestamptz NOT NULL,
    CHECK ((event_type = 'ACTIVATED' AND idempotency_key IS NOT NULL)
        OR (event_type <> 'ACTIVATED' AND idempotency_key IS NULL))
);

CREATE INDEX schedule_activation_history_world_time
    ON core.schedule_activation_history (world_id, recorded_at, history_id);

CREATE UNIQUE INDEX schedule_activation_history_activation_once
    ON core.schedule_activation_history (activation_id)
    WHERE event_type = 'ACTIVATED';

CREATE UNIQUE INDEX schedule_activation_history_idempotency_once
    ON core.schedule_activation_history (idempotency_key)
    WHERE event_type = 'ACTIVATED';
