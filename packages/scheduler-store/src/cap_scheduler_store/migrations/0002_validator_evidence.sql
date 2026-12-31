CREATE TABLE IF NOT EXISTS scheduler.schedule_validation_evidence (
    evidence_id TEXT PRIMARY KEY,
    evidence_digest TEXT NOT NULL,
    world_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    proposal_id TEXT NOT NULL,
    schedule_id TEXT NOT NULL,
    schedule_revision TEXT NOT NULL,
    source_revision_id TEXT NOT NULL,
    source_digest TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('VALID', 'INVALID', 'INCOMPLETE')),
    payload_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_schedule_validation_evidence_context
    ON scheduler.schedule_validation_evidence (
        world_id, run_id, branch_id, schedule_id, schedule_revision
    );
