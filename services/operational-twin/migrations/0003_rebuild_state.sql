CREATE TABLE IF NOT EXISTS twin.rebuild_state (
    world_id text NOT NULL,
    branch_id text NOT NULL,
    mode text NOT NULL CHECK (mode IN ('FULL', 'PARTIAL')),
    started_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (world_id, branch_id)
);
