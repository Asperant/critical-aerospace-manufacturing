CREATE TABLE IF NOT EXISTS twin.facility_snapshot (
    world_id text NOT NULL,
    branch_id text NOT NULL,
    simulation_run_id text,
    snapshot_revision text NOT NULL,
    snapshot_time timestamptz NOT NULL,
    freshness_status text NOT NULL CHECK (
        freshness_status IN ('FRESH', 'DEGRADED', 'STALE', 'UNKNOWN')
    ),
    completeness_status text NOT NULL CHECK (
        completeness_status IN ('COMPLETE', 'PARTIAL', 'UNKNOWN')
    ),
    projection_status text NOT NULL CHECK (
        projection_status IN ('FRESH', 'STALE', 'DEGRADED')
    ),
    document jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (world_id, branch_id)
);
