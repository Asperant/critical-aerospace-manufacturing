-- WP-HITL-007: break-glass grants, BREAK_GLASS_USED audit records and mandatory
-- post-action reviews. Append-only; hard invariants are enforced here as well as
-- in the application so a direct row cannot widen what break-glass may do.
CREATE SCHEMA IF NOT EXISTS audit;

CREATE TABLE IF NOT EXISTS audit.break_glass_grants (
    grant_id text PRIMARY KEY,
    actor_id text NOT NULL,
    actor_type text NOT NULL CHECK (actor_type = 'HUMAN'),
    actor_role text NOT NULL,
    authority_level text NOT NULL CHECK (authority_level = 'L4'),
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    incident_ref text NOT NULL CHECK (btrim(incident_ref) <> ''),
    action_class text NOT NULL
        CHECK (action_class NOT IN ('DIRECT_DATABASE_MUTATION', 'AI_BREAK_GLASS')),
    action_id text NOT NULL,
    target_kind text NOT NULL,
    target_id text NOT NULL,
    world_id text NOT NULL,
    environment_id text NOT NULL,
    overrides text[] NOT NULL CHECK (
        cardinality(overrides) > 0
        AND overrides <@ ARRAY['APPROVAL_QUORUM', 'SOFT_GOVERNANCE_GATE', 'TIMING_CONSTRAINT']::text[]
    ),
    policy_ref text NOT NULL,
    policy_version text NOT NULL,
    policy_decision text NOT NULL CHECK (policy_decision = 'BREAK_GLASS_ONLY'),
    granted_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    record_json jsonb NOT NULL,
    record_sha256 text NOT NULL CHECK (record_sha256 ~ '^[0-9a-f]{64}$'),
    CHECK (expires_at > granted_at),
    UNIQUE (grant_id, actor_id, action_id, target_kind, target_id, world_id)
);

CREATE TABLE IF NOT EXISTS audit.break_glass_uses (
    use_id text PRIMARY KEY,
    grant_id text NOT NULL,
    actor_id text NOT NULL,
    action_id text NOT NULL,
    target_kind text NOT NULL,
    target_id text NOT NULL,
    world_id text NOT NULL,
    event_type text NOT NULL CHECK (event_type = 'BREAK_GLASS_USED'),
    severity text NOT NULL CHECK (severity = 'HIGH'),
    command_ref text NOT NULL CHECK (btrim(command_ref) <> ''),
    command_schema text NOT NULL CHECK (btrim(command_schema) <> ''),
    used_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    record_json jsonb NOT NULL,
    record_sha256 text NOT NULL CHECK (record_sha256 ~ '^[0-9a-f]{64}$'),
    FOREIGN KEY (grant_id, actor_id, action_id, target_kind, target_id, world_id)
        REFERENCES audit.break_glass_grants
            (grant_id, actor_id, action_id, target_kind, target_id, world_id)
);

CREATE INDEX IF NOT EXISTS break_glass_uses_grant_idx
    ON audit.break_glass_uses (grant_id, used_at);

CREATE TABLE IF NOT EXISTS audit.break_glass_reviews (
    review_id text PRIMARY KEY,
    use_id text NOT NULL UNIQUE REFERENCES audit.break_glass_uses (use_id),
    reviewer_id text NOT NULL,
    reviewer_type text NOT NULL CHECK (reviewer_type = 'HUMAN'),
    corrective_action_required boolean NOT NULL,
    reviewed_at timestamptz NOT NULL,
    record_json jsonb NOT NULL,
    record_sha256 text NOT NULL CHECK (record_sha256 ~ '^[0-9a-f]{64}$')
);

CREATE OR REPLACE FUNCTION audit.check_break_glass_use_window()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    window_start timestamptz;
    window_end timestamptz;
BEGIN
    SELECT granted_at, expires_at INTO window_start, window_end
    FROM audit.break_glass_grants WHERE grant_id = NEW.grant_id;
    IF NOT FOUND OR NEW.used_at < window_start OR NEW.used_at >= window_end THEN
        RAISE EXCEPTION 'break-glass use outside its grant window';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS break_glass_uses_window ON audit.break_glass_uses;
CREATE TRIGGER break_glass_uses_window
    BEFORE INSERT ON audit.break_glass_uses
    FOR EACH ROW EXECUTE FUNCTION audit.check_break_glass_use_window();

CREATE OR REPLACE FUNCTION audit.reject_break_glass_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'break-glass audit records are append-only';
    RETURN OLD;
END;
$$;

DROP TRIGGER IF EXISTS break_glass_grants_no_update_delete ON audit.break_glass_grants;
CREATE TRIGGER break_glass_grants_no_update_delete
    BEFORE UPDATE OR DELETE ON audit.break_glass_grants
    FOR EACH ROW EXECUTE FUNCTION audit.reject_break_glass_mutation();
DROP TRIGGER IF EXISTS break_glass_uses_no_update_delete ON audit.break_glass_uses;
CREATE TRIGGER break_glass_uses_no_update_delete
    BEFORE UPDATE OR DELETE ON audit.break_glass_uses
    FOR EACH ROW EXECUTE FUNCTION audit.reject_break_glass_mutation();
DROP TRIGGER IF EXISTS break_glass_reviews_no_update_delete ON audit.break_glass_reviews;
CREATE TRIGGER break_glass_reviews_no_update_delete
    BEFORE UPDATE OR DELETE ON audit.break_glass_reviews
    FOR EACH ROW EXECUTE FUNCTION audit.reject_break_glass_mutation();

REVOKE UPDATE, DELETE, TRUNCATE ON audit.break_glass_grants FROM PUBLIC;
REVOKE UPDATE, DELETE, TRUNCATE ON audit.break_glass_uses FROM PUBLIC;
REVOKE UPDATE, DELETE, TRUNCATE ON audit.break_glass_reviews FROM PUBLIC;
