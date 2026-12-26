-- WP-EVT-004 (FR-EVT-009, FR-EVT-010): per-consumer quarantine and ReplayRun records,
-- installed in the same private schema as the processed-message ledger. There is
-- no global DLQ: every consumer schema holds only its own failures and replays.
CREATE TABLE {schema}.dead_letter (
    dead_letter_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    consumer_scope text NOT NULL CHECK (consumer_scope ~ '\S'),
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{{64}}$'),
    -- NULL only when the payload carried no readable original event_id.
    event_id text CHECK (event_id IS NULL OR event_id ~ '\S'),
    payload bytea NOT NULL,
    failure_type text NOT NULL CHECK (failure_type IN ('POISON', 'RETRY_EXHAUSTED')),
    failure_summary text NOT NULL CHECK (length(failure_summary) BETWEEN 1 AND 500),
    attempt_count integer NOT NULL CHECK (attempt_count >= 1),
    first_failed_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    last_failed_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    status text NOT NULL DEFAULT 'QUARANTINED'
        CHECK (status IN ('QUARANTINED', 'REDRIVEN')),
    resolved_at timestamptz,
    resolved_by text,
    resolution text CHECK (resolution IS NULL OR resolution IN ('processed', 'duplicate')),
    CHECK ((status = 'QUARANTINED') = (resolved_at IS NULL)),
    CHECK ((status = 'QUARANTINED') = (resolved_by IS NULL)),
    CHECK ((status = 'QUARANTINED') = (resolution IS NULL)),
    UNIQUE (consumer_scope, payload_sha256)
);
CREATE INDEX dead_letter_open ON {schema}.dead_letter (consumer_scope, first_failed_at)
    WHERE status = 'QUARANTINED';
CREATE TABLE {schema}.replay_run (
    replay_id text PRIMARY KEY CHECK (replay_id ~ '\S'),
    consumer_scope text NOT NULL CHECK (consumer_scope ~ '\S'),
    target text NOT NULL CHECK (target ~ '\S'),
    source_stream text NOT NULL CHECK (source_stream ~ '\S'),
    source_subject text NOT NULL CHECK (source_subject ~ '\S'),
    first_sequence bigint NOT NULL CHECK (first_sequence >= 1),
    last_sequence bigint NOT NULL CHECK (last_sequence >= first_sequence),
    world_id text NOT NULL CHECK (world_id ~ '\S'),
    branch_id text NOT NULL CHECK (branch_id ~ '\S'),
    initiator text NOT NULL CHECK (initiator ~ '\S'),
    purpose text NOT NULL CHECK (purpose ~ '\S'),
    status text NOT NULL DEFAULT 'RUNNING'
        CHECK (status IN ('RUNNING', 'COMPLETED', 'FAILED')),
    started_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    completed_at timestamptz,
    processed_count integer NOT NULL DEFAULT 0 CHECK (processed_count >= 0),
    duplicate_count integer NOT NULL DEFAULT 0 CHECK (duplicate_count >= 0),
    failure_summary text CHECK (failure_summary IS NULL OR length(failure_summary) <= 500),
    CHECK ((status = 'RUNNING') = (completed_at IS NULL)),
    CHECK ((status = 'FAILED') = (failure_summary IS NOT NULL))
);
