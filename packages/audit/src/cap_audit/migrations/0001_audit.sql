-- WP-OBS-004: protected-action audit store (02 "Audit Architecture", AUD-N1..N5).
-- Durable, append-only rows in the `audit` schema of the canonical relational
-- store, never in the observability backend. The audit retention class is fixed
-- and independent of any telemetry rotation/expiry policy (AUD-N5, ARCH-INV-066):
-- there is no expiry column and no runtime DELETE path. Triggers reject UPDATE,
-- DELETE and TRUNCATE for every role, the schema owner included.
CREATE SCHEMA IF NOT EXISTS audit AUTHORIZATION CURRENT_USER;
REVOKE ALL ON SCHEMA audit FROM PUBLIC;

CREATE TABLE audit.schema_migration (
    version text PRIMARY KEY,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    runtime_role text NOT NULL
);

CREATE TABLE audit.protected_action_record (
    sequence bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id uuid NOT NULL UNIQUE,
    category text NOT NULL CHECK (category IN (
        'ROLE_POLICY_CHANGE', 'APPROVAL', 'PROTECTED_COMMAND', 'BREAK_GLASS',
        'DEPLOYMENT', 'PRIVILEGED_CONFIG_CHANGE', 'SECURITY_SETTINGS_CHANGE',
        'MODEL_PROMOTION', 'SUPPLY_CHAIN_GATE')),
    action_id text NOT NULL CHECK (length(action_id) BETWEEN 1 AND 200),
    actor_id text NOT NULL CHECK (length(actor_id) BETWEEN 1 AND 200),
    world_id text NOT NULL CHECK (length(world_id) BETWEEN 1 AND 200),
    environment_id text NOT NULL CHECK (length(environment_id) BETWEEN 1 AND 200),
    outcome text NOT NULL CHECK (outcome IN ('VERIFIED', 'MISMATCH', 'NOT_EXECUTED')),
    retention_class text NOT NULL DEFAULT 'AUDIT_PROTECTED' CHECK (retention_class = 'AUDIT_PROTECTED'),
    -- The canonical JSON text is the record of truth; its digest is checked here
    -- and on every read. jsonb is derived from it for querying only.
    record_canonical text NOT NULL,
    record jsonb GENERATED ALWAYS AS (record_canonical::jsonb) STORED
        CHECK (record ->> 'schema' IS NOT DISTINCT FROM 'cap.protected-action-audit/v1'),
    record_sha256 text NOT NULL
        CHECK (record_sha256 = encode(sha256(convert_to(record_canonical, 'UTF8')), 'hex')),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    -- NULL-safe: a missing key must fail the CHECK, not evaluate to NULL and pass.
    CHECK (record ->> 'record_id' IS NOT DISTINCT FROM record_id::text),
    CHECK (record ->> 'category' IS NOT DISTINCT FROM category),
    CHECK (record ->> 'action_id' IS NOT DISTINCT FROM action_id),
    CHECK (record -> 'actor' ->> 'id' IS NOT DISTINCT FROM actor_id),
    CHECK (record -> 'world' ->> 'world_id' IS NOT DISTINCT FROM world_id),
    CHECK (record ->> 'environment_id' IS NOT DISTINCT FROM environment_id),
    CHECK (record -> 'effect' ->> 'status' IS NOT DISTINCT FROM outcome),
    -- AUD-N2: actor, bound plan, approval, policy, effect and world/environment.
    CHECK (jsonb_typeof(record -> 'actor') IS NOT DISTINCT FROM 'object'),
    CHECK (jsonb_typeof(record -> 'plan') IS NOT DISTINCT FROM 'object'),
    CHECK (jsonb_typeof(record -> 'approval') IS NOT DISTINCT FROM 'object'),
    CHECK (jsonb_typeof(record -> 'policy') IS NOT DISTINCT FROM 'object'),
    CHECK (CASE WHEN outcome = 'NOT_EXECUTED'
        THEN coalesce(jsonb_typeof(record -> 'command'), 'null') = 'null'
        ELSE jsonb_typeof(record -> 'command') IS NOT DISTINCT FROM 'object' END),
    CHECK (outcome = 'NOT_EXECUTED' OR jsonb_typeof(record -> 'verification') IS NOT DISTINCT FROM 'object')
);
CREATE INDEX protected_action_record_action ON audit.protected_action_record (action_id, sequence);
CREATE INDEX protected_action_record_actor ON audit.protected_action_record (actor_id, recorded_at);
CREATE INDEX protected_action_record_category ON audit.protected_action_record (category, recorded_at);

CREATE FUNCTION audit.reject_mutation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'protected audit records are append-only (% rejected)', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END
$$;

CREATE TRIGGER protected_action_record_append_only
    BEFORE UPDATE OR DELETE ON audit.protected_action_record
    FOR EACH ROW EXECUTE FUNCTION audit.reject_mutation();
CREATE TRIGGER protected_action_record_no_truncate
    BEFORE TRUNCATE ON audit.protected_action_record
    FOR EACH STATEMENT EXECUTE FUNCTION audit.reject_mutation();
