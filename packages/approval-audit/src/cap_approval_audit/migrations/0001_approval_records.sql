-- WP-HITL-005: application audit data is stored separately from telemetry.
CREATE SCHEMA IF NOT EXISTS audit;

CREATE TABLE IF NOT EXISTS audit.approval_records (
    approval_record_id text PRIMARY KEY,
    schema_version text NOT NULL CHECK (schema_version = 'approval-record.v1'),
    approval_request_id text NOT NULL,
    action_class text NOT NULL,
    subject_kind text NOT NULL,
    subject_id text NOT NULL,
    actor_id text NOT NULL,
    actor_type text NOT NULL CHECK (actor_type IN ('HUMAN', 'SERVICE')),
    actor_role text NOT NULL,
    authority_level text NOT NULL,
    decision text NOT NULL CHECK (
        decision IN ('APPROVED', 'REJECTED', 'CHANGES_REQUESTED', 'REQUEST_ALTERNATIVE')
    ),
    decision_reason text NOT NULL,
    policy_ref text NOT NULL,
    policy_version text NOT NULL,
    policy_result text NOT NULL,
    proposal_ref text NOT NULL,
    plan_ref text,
    plan_sha256 text CHECK (plan_sha256 IS NULL OR plan_sha256 ~ '^[0-9a-f]{64}$'),
    command_ref text,
    command_version text,
    command_sha256 text CHECK (command_sha256 IS NULL OR command_sha256 ~ '^[0-9a-f]{64}$'),
    effect_ref text,
    verification_ref text,
    action_outcome text NOT NULL CHECK (
        action_outcome IN (
            'NOT_EXECUTED', 'COMMAND_ISSUED', 'EFFECT_OBSERVED',
            'EFFECT_VERIFIED', 'EFFECT_FAILED'
        )
    ),
    world_id text NOT NULL,
    environment_id text NOT NULL,
    revision_binding_sha256 text NOT NULL
        CHECK (revision_binding_sha256 ~ '^[0-9a-f]{64}$'),
    proposed_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    executed_at timestamptz,
    effect_at timestamptz,
    verified_at timestamptz,
    record_json jsonb NOT NULL,
    record_sha256 text NOT NULL CHECK (record_sha256 ~ '^[0-9a-f]{64}$'),
    CHECK ((plan_ref IS NULL) = (plan_sha256 IS NULL)),
    CHECK (
        (command_ref IS NULL) = (command_version IS NULL)
        AND (command_ref IS NULL) = (command_sha256 IS NULL)
    ),
    CHECK (decision = 'APPROVED' OR action_outcome = 'NOT_EXECUTED'),
    CHECK (
        (action_outcome = 'NOT_EXECUTED'
            AND command_ref IS NULL AND executed_at IS NULL
            AND effect_ref IS NULL AND effect_at IS NULL
            AND verification_ref IS NULL AND verified_at IS NULL)
        OR
        (action_outcome = 'COMMAND_ISSUED'
            AND command_ref IS NOT NULL AND executed_at IS NOT NULL
            AND effect_ref IS NULL AND effect_at IS NULL
            AND verification_ref IS NULL AND verified_at IS NULL)
        OR
        (action_outcome = 'EFFECT_OBSERVED'
            AND command_ref IS NOT NULL AND executed_at IS NOT NULL
            AND effect_ref IS NOT NULL AND effect_at IS NOT NULL
            AND verification_ref IS NULL AND verified_at IS NULL)
        OR
        (action_outcome IN ('EFFECT_VERIFIED', 'EFFECT_FAILED')
            AND command_ref IS NOT NULL AND executed_at IS NOT NULL
            AND effect_ref IS NOT NULL AND effect_at IS NOT NULL
            AND verification_ref IS NOT NULL AND verified_at IS NOT NULL)
    ),
    CHECK (recorded_at >= proposed_at),
    CHECK (executed_at IS NULL OR executed_at >= recorded_at),
    CHECK (effect_at IS NULL OR effect_at >= executed_at),
    CHECK (verified_at IS NULL OR verified_at >= effect_at)
);

CREATE INDEX IF NOT EXISTS approval_records_request_idx
    ON audit.approval_records (approval_request_id, recorded_at);
CREATE INDEX IF NOT EXISTS approval_records_subject_idx
    ON audit.approval_records (subject_kind, subject_id, recorded_at);
CREATE INDEX IF NOT EXISTS approval_records_proposal_idx
    ON audit.approval_records (proposal_ref, recorded_at);
CREATE INDEX IF NOT EXISTS approval_records_command_idx
    ON audit.approval_records (command_ref, recorded_at);

CREATE OR REPLACE FUNCTION audit.reject_approval_record_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'approval audit records are append-only';
    RETURN OLD;
END;
$$;

DROP TRIGGER IF EXISTS approval_records_no_update_delete
    ON audit.approval_records;
CREATE TRIGGER approval_records_no_update_delete
    BEFORE UPDATE OR DELETE ON audit.approval_records
    FOR EACH ROW EXECUTE FUNCTION audit.reject_approval_record_mutation();

REVOKE UPDATE, DELETE ON audit.approval_records FROM PUBLIC;
