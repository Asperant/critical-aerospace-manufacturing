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
    source_digest text CHECK (source_digest IS NULL OR source_digest ~ '^sha256:[0-9a-f]{64}$'),
    proposal_id text CHECK (proposal_id IS NULL OR proposal_id ~ '\S'),
    run_id text CHECK (run_id IS NULL OR run_id ~ '\S'),
    branch_id text CHECK (branch_id IS NULL OR branch_id ~ '\S'),
    validator_evidence_id text CHECK (validator_evidence_id IS NULL OR validator_evidence_id ~ '\S'),
    validator_evidence_digest text CHECK (validator_evidence_digest IS NULL OR validator_evidence_digest ~ '^sha256:[0-9a-f]{64}$'),
    approval_id text CHECK (approval_id IS NULL OR approval_id ~ '\S'),
    approver_id text CHECK (approver_id IS NULL OR approver_id ~ '\S'),
    policy_revision text CHECK (policy_revision IS NULL OR policy_revision ~ '\S'),
    current_source_revision text CHECK (current_source_revision IS NULL OR current_source_revision ~ '\S'),
    detail text CHECK (detail IS NULL OR detail ~ '\S'),
    recorded_at timestamptz NOT NULL,
    CHECK ((event_type = 'ACTIVATED' AND idempotency_key IS NOT NULL)
        OR (event_type <> 'ACTIVATED' AND idempotency_key IS NULL)),
    CHECK (event_type <> 'ACTIVATED' OR (
        proposal_id IS NOT NULL AND run_id IS NOT NULL AND branch_id IS NOT NULL
        AND source_digest IS NOT NULL AND validator_evidence_id IS NOT NULL
        AND validator_evidence_digest IS NOT NULL
        AND approval_id IS NOT NULL AND approver_id IS NOT NULL AND policy_revision IS NOT NULL
    ))
);

CREATE INDEX schedule_activation_history_world_time
    ON core.schedule_activation_history (world_id, recorded_at, history_id);

CREATE UNIQUE INDEX schedule_activation_history_activation_once
    ON core.schedule_activation_history (activation_id)
    WHERE event_type = 'ACTIVATED';

CREATE UNIQUE INDEX schedule_activation_history_idempotency_once
    ON core.schedule_activation_history (idempotency_key)
    WHERE event_type = 'ACTIVATED';

ALTER TABLE core.outbox DROP CONSTRAINT outbox_event_type_check;
ALTER TABLE core.outbox ADD CONSTRAINT outbox_event_type_check
    CHECK (event_type IN (
        'production.lot-held',
        'production.lot-dispatch-authorized',
        'planning.schedule-activated',
        'planning.schedule-invalidated'
    ));


ALTER TABLE core.outbox DROP CONSTRAINT outbox_check;
ALTER TABLE core.outbox ADD CONSTRAINT outbox_check CHECK (
    (
        event_type = 'production.lot-held'
        AND payload ->> 'lot_id' = aggregate_id
        AND payload ->> 'event_type' = event_type
        AND payload ->> 'schema_version' = schema_version::text
        AND payload ->> 'aggregate_version' = aggregate_version::text
    ) OR (
        event_type = 'production.lot-dispatch-authorized'
        AND payload ->> 'lot_id' = aggregate_id
        AND payload ->> 'event_type' = event_type
        AND schema_version = 1
        AND payload ->> 'schema_version' = '1'
        AND payload ->> 'aggregate_version' = aggregate_version::text
    ) OR (
        event_type IN ('planning.schedule-activated', 'planning.schedule-invalidated')
        AND payload ->> 'schedule_id' = aggregate_id
        AND payload ->> 'event_type' = event_type
        AND schema_version = 1
        AND payload ->> 'schema_version' = '1'
        AND payload ->> 'aggregate_version' = aggregate_version::text
    )
);
