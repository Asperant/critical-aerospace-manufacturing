CREATE TABLE {schema}.effect_ledger (
    world_id text NOT NULL CHECK (world_id !~ '^[[:space:]]*$'),
    action_id text NOT NULL CHECK (action_id !~ '^[[:space:]]*$'),
    environment_id text NOT NULL CHECK (environment_id !~ '^[[:space:]]*$'),
    command_id text NOT NULL CHECK (command_id !~ '^[[:space:]]*$'),
    idempotency_key text NOT NULL CHECK (idempotency_key !~ '^[[:space:]]*$'),
    command_digest text NOT NULL CHECK (command_digest ~ '^sha256:[0-9a-f]{{64}}$'),
    status text NOT NULL CHECK (
        status IN ('IN_FLIGHT', 'ACCEPTED', 'REJECTED', 'UNRESOLVED', 'CONFLICT')
    ),
    outcome_id text,
    core_event_id text CHECK (
        core_event_id IS NULL OR core_event_id !~ '^[[:space:]]*$'
    ),
    claimed_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    PRIMARY KEY (world_id, action_id),
    UNIQUE (world_id, command_id),
    UNIQUE (world_id, idempotency_key),
    CHECK (core_event_id IS NULL OR status = 'ACCEPTED')
);
CREATE TABLE {schema}.schema_migration (
    version text PRIMARY KEY,
    sha256 text NOT NULL,
    runtime_role text NOT NULL
);
