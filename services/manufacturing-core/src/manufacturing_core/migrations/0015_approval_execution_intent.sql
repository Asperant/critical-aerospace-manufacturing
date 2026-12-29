CREATE TABLE IF NOT EXISTS core.approval_execution_intent (
    idempotency_key text PRIMARY KEY CHECK (idempotency_key ~ '\S'),
    approval_request_id text NOT NULL CHECK (approval_request_id ~ '\S'),
    binding_sha256 text NOT NULL CHECK (binding_sha256 ~ '^[0-9a-f]{64}$'),
    command_fingerprint text NOT NULL CHECK (command_fingerprint ~ '^[0-9a-f]{64}$'),
    status text NOT NULL CHECK (status IN ('CONSUMING', 'COMMITTED')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
