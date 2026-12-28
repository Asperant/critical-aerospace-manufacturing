CREATE TABLE IF NOT EXISTS simulator.world_context (
    world_id text PRIMARY KEY CHECK (length(trim(world_id)) > 0),
    world_kind text NOT NULL CHECK (world_kind IN ('PRIMARY', 'WHAT_IF', 'REPLAY', 'EVALUATION')),
    simulation_run_id text NOT NULL CHECK (length(trim(simulation_run_id)) > 0),
    branch_id text NOT NULL CHECK (length(trim(branch_id)) > 0),
    parent_world_id text NULL REFERENCES simulator.world_context(world_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (parent_world_id IS NULL OR parent_world_id <> world_id),
    CHECK (world_kind <> 'PRIMARY' OR parent_world_id IS NULL)
);

CREATE INDEX IF NOT EXISTS world_context_parent_idx
    ON simulator.world_context (parent_world_id)
    WHERE parent_world_id IS NOT NULL;
