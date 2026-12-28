-- WP-HITL-005 / CHG-107: immutable request snapshots and decision replay keys.
CREATE TABLE IF NOT EXISTS audit.approval_requests (
    approval_request_id text PRIMARY KEY,
    requester_id text NOT NULL,
    actor_assertion_jti text NOT NULL UNIQUE,
    idempotency_key text NOT NULL,
    binding_json jsonb NOT NULL CHECK (jsonb_typeof(binding_json) = 'object'),
    presentation_json jsonb NOT NULL CHECK (jsonb_typeof(presentation_json) = 'object'),
    binding_sha256 text NOT NULL CHECK (binding_sha256 ~ '^[0-9a-f]{64}$'),
    request_sha256 text NOT NULL CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (expires_at > created_at),
    UNIQUE (requester_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS approval_requests_status_idx
    ON audit.approval_requests (expires_at, created_at);
CREATE INDEX IF NOT EXISTS approval_requests_proposal_idx
    ON audit.approval_requests ((binding_json ->> 'action_proposal_id'), created_at);
CREATE INDEX IF NOT EXISTS approval_requests_world_scope_idx
    ON audit.approval_requests (
        (binding_json ->> 'world_id'), (binding_json ->> 'run_id'),
        (binding_json ->> 'branch_id'), created_at
    );

CREATE TABLE IF NOT EXISTS audit.approval_decision_idempotency (
    approval_request_id text NOT NULL REFERENCES audit.approval_requests(approval_request_id),
    approver_id text NOT NULL,
    idempotency_key text NOT NULL,
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    actor_assertion_jti text NOT NULL UNIQUE,
    approval_record_id text NOT NULL UNIQUE
        REFERENCES audit.approval_records(approval_record_id),
    recorded_at timestamptz NOT NULL,
    PRIMARY KEY (approval_request_id, approver_id, idempotency_key)
);
CREATE OR REPLACE FUNCTION audit.reject_approval_request_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'approval request and decision idempotency records are append-only';
    RETURN OLD;
END;
$$;
DROP TRIGGER IF EXISTS approval_requests_no_update_delete ON audit.approval_requests;
CREATE TRIGGER approval_requests_no_update_delete
    BEFORE UPDATE OR DELETE ON audit.approval_requests
    FOR EACH ROW EXECUTE FUNCTION audit.reject_approval_request_mutation();
DROP TRIGGER IF EXISTS approval_decision_idempotency_no_update_delete
    ON audit.approval_decision_idempotency;
CREATE TRIGGER approval_decision_idempotency_no_update_delete
    BEFORE UPDATE OR DELETE ON audit.approval_decision_idempotency
    FOR EACH ROW EXECUTE FUNCTION audit.reject_approval_request_mutation();

REVOKE UPDATE, DELETE ON audit.approval_requests FROM PUBLIC;
REVOKE UPDATE, DELETE ON audit.approval_decision_idempotency FROM PUBLIC;
