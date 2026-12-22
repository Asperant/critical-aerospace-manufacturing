CREATE TABLE {schema}.workflow_history_projection (
    workflow_id text NOT NULL CHECK (workflow_id !~ '^[[:space:]]*$'),
    run_id text NOT NULL CHECK (run_id !~ '^[[:space:]]*$'),
    world_id text NOT NULL CHECK (world_id !~ '^[[:space:]]*$'),
    environment_id text NOT NULL CHECK (environment_id !~ '^[[:space:]]*$'),
    branch_id text CHECK (branch_id IS NULL OR branch_id !~ '^[[:space:]]*$'),
    branch_binding_source text CHECK (
        branch_binding_source IS NULL
        OR branch_binding_source IN (
            'WORKFLOW_CONTEXT',
            'APPROVAL_REQUEST_BINDING',
            'TRUSTED_POLICY_CONTEXT'
        )
    ),
    simulation_run_id text CHECK (
        simulation_run_id IS NULL OR simulation_run_id !~ '^[[:space:]]*$'
    ),
    action_id text NOT NULL CHECK (action_id !~ '^[[:space:]]*$'),
    correlation_id text CHECK (
        correlation_id IS NULL OR correlation_id !~ '^[[:space:]]*$'
    ),
    recorded_at timestamptz NOT NULL,
    workflow_state text NOT NULL CHECK (workflow_state !~ '^[[:space:]]*$'),
    wait_reason text,
    engine_status text NOT NULL CHECK (engine_status !~ '^[[:space:]]*$'),
    observation text NOT NULL CHECK (
        observation IN ('CURRENT', 'TERMINAL', 'LAST_OBSERVED', 'UNAVAILABLE')
    ),
    end_reason text,
    approval_link jsonb CHECK (
        approval_link IS NULL OR jsonb_typeof(approval_link) = 'object'
    ),
    outcome jsonb CHECK (
        outcome IS NULL OR jsonb_typeof(outcome) = 'object'
    ),
    timeline_length integer NOT NULL CHECK (timeline_length >= 1),
    content_digest text NOT NULL CHECK (content_digest ~ '^sha256:[0-9a-f]{{64}}$'),
    v2_content_digest text CHECK (
        v2_content_digest IS NULL OR v2_content_digest ~ '^sha256:[0-9a-f]{{64}}$'
    ),
    projection_payload jsonb NOT NULL CHECK (jsonb_typeof(projection_payload) = 'object'),
    created_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    PRIMARY KEY (workflow_id, run_id),
    CHECK ((branch_id IS NULL) = (branch_binding_source IS NULL)),
    CHECK ((branch_id IS NULL) = (v2_content_digest IS NULL))
);
CREATE INDEX workflow_history_projection_world_idx
    ON {schema}.workflow_history_projection (world_id, recorded_at DESC, workflow_id, run_id);
CREATE INDEX workflow_history_projection_world_branch_idx
    ON {schema}.workflow_history_projection (world_id, branch_id, recorded_at DESC, workflow_id, run_id)
    WHERE branch_id IS NOT NULL;
CREATE TABLE {schema}.schema_migration (
    version text PRIMARY KEY,
    sha256 text NOT NULL,
    runtime_role text NOT NULL
);
