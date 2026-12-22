-- WP-CORE-004: durable Core acceptance and append-only approval genealogy.
-- This is distinct from physical process execution and from HITL consumption.
CREATE TABLE core.rework_command (
    command_id uuid PRIMARY KEY REFERENCES core.command_idempotency(command_id),
    idempotency_key text NOT NULL UNIQUE REFERENCES core.command_idempotency(idempotency_key),
    approval_request_id text NOT NULL CHECK (approval_request_id ~ '\S'),
    approval_binding jsonb NOT NULL CHECK (jsonb_typeof(approval_binding) = 'object'),
    approval_record_ids jsonb NOT NULL CHECK (
        jsonb_typeof(approval_record_ids) = 'array' AND jsonb_array_length(approval_record_ids) > 0
    ),
    approver_ids jsonb NOT NULL CHECK (
        jsonb_typeof(approver_ids) = 'array' AND jsonb_array_length(approver_ids) > 0
    ),
    authenticated_consumer_id text NOT NULL CHECK (authenticated_consumer_id ~ '\S'),
    binding_sha256 text NOT NULL CHECK (binding_sha256 ~ '^[0-9a-f]{64}$'),
    consumption_id text NOT NULL UNIQUE CHECK (consumption_id ~ '\S'),
    directive_id text NOT NULL,
    directive_revision text NOT NULL CHECK (directive_revision ~ '\S'),
    proposal_id text NOT NULL CHECK (proposal_id ~ '\S'),
    proposal_revision text NOT NULL CHECK (proposal_revision ~ '\S'),
    component_id text NOT NULL REFERENCES core.serialized_component(id),
    lot_id text NOT NULL REFERENCES core.lot(id),
    target_revision text NOT NULL CHECK (target_revision ~ '\S'),
    world_id text NOT NULL CHECK (world_id ~ '\S'),
    policy_version text NOT NULL CHECK (policy_version ~ '\S'),
    expires_at timestamptz NOT NULL,
    route_id text NOT NULL,
    route_revision text NOT NULL CHECK (route_revision ~ '\S'),
    route_visit_id text NOT NULL CHECK (route_visit_id ~ '\S'),
    operation_id text NOT NULL CHECK (operation_id ~ '\S'),
    requested_by text NOT NULL CHECK (requested_by ~ '\S'),
    consumed_at timestamptz NOT NULL,
    accepted_at timestamptz NOT NULL CHECK (accepted_at >= consumed_at),
    UNIQUE (directive_id),
    FOREIGN KEY (directive_id, component_id)
        REFERENCES core.rework_directive(id, component_id),
    FOREIGN KEY (directive_id, route_id, route_revision)
        REFERENCES core.rework_directive(id, rework_route_id, rework_route_revision),
    CHECK (expires_at > consumed_at)
);
