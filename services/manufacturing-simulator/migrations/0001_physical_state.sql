CREATE SCHEMA IF NOT EXISTS simulator;
REVOKE ALL ON SCHEMA simulator FROM PUBLIC;

CREATE TABLE IF NOT EXISTS simulator.physical_state_snapshot (
    world_id text NOT NULL CHECK (length(trim(world_id)) > 0),
    simulation_run_id text NOT NULL CHECK (length(trim(simulation_run_id)) > 0),
    branch_id text NOT NULL CHECK (length(trim(branch_id)) > 0),
    state_revision text NOT NULL CHECK (length(trim(state_revision)) > 0),
    simulation_time bigint NOT NULL CHECK (simulation_time >= 0),
    captured_at timestamptz NOT NULL,
    payload jsonb NOT NULL,
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (world_id, simulation_run_id, branch_id, state_revision),
    CHECK (
        payload ->> 'contract_version' = 'simulator.physical-facility-state.v1'
        AND payload ->> 'world_id' = world_id
        AND payload ->> 'simulation_run_id' = simulation_run_id
        AND payload ->> 'branch_id' = branch_id
        AND payload ->> 'state_revision' = state_revision
        AND (payload ->> 'simulation_time')::bigint = simulation_time
    )
);

CREATE INDEX IF NOT EXISTS physical_state_snapshot_latest_idx
    ON simulator.physical_state_snapshot
       (world_id, simulation_run_id, branch_id, simulation_time DESC, captured_at DESC);
