-- A consumed approval is a HITL authorization fact, not command execution proof.
CREATE TABLE IF NOT EXISTS audit.approval_consumptions (
    consumption_id text PRIMARY KEY,
    approval_request_id text NOT NULL UNIQUE,
    approval_record_ids jsonb NOT NULL CHECK (jsonb_typeof(approval_record_ids) = 'array'),
    idempotency_key text NOT NULL,
    binding_sha256 text NOT NULL CHECK (binding_sha256 ~ '^[0-9a-f]{64}$'),
    authenticated_consumer_id text NOT NULL,
    consumed_at timestamptz NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS approval_consumptions_key_idx
    ON audit.approval_consumptions (approval_request_id, idempotency_key);
REVOKE UPDATE, DELETE ON audit.approval_consumptions FROM PUBLIC;
DROP TRIGGER IF EXISTS approval_consumptions_no_update_delete
    ON audit.approval_consumptions;
CREATE TRIGGER approval_consumptions_no_update_delete
    BEFORE UPDATE OR DELETE ON audit.approval_consumptions
    FOR EACH ROW EXECUTE FUNCTION audit.reject_approval_record_mutation();
