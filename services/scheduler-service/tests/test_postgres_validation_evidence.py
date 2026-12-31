"""Unit and PostgreSQL 18 integration tests for PostgresValidationEvidenceStore (CHG-162)."""

from __future__ import annotations

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from cap_scheduler_store import (
    PostgresValidationEvidenceStore,
    ValidationEvidenceConflict,
    ValidationEvidenceNotFound,
    migrate,
    open_connection_factory,
)
from psycopg import Connection, sql
from psycopg.rows import DictRow, dict_row
from schedule_validator.model import (
    VALIDATOR_ID,
    VALIDATOR_VERSION,
    CandidateReport,
    Status,
    ValidationReport,
)
from schedule_validator.store import build_bound_validation_evidence

NOW = datetime(2026, 12, 31, 0, 0, tzinfo=UTC)
DIGEST_A = "sha256:" + ("a" * 64)
DIGEST_B = "sha256:" + ("b" * 64)
REV_FP = "rev-fp-v1:" + ("c" * 64)


def _record(
    *,
    evidence_id: str = "ev-pg-1",
    world_id: str = "DEMO-WORLD",
    lot_id: str = "LOT-1",
) -> Any:
    plan: dict[str, Any] = {
        "contract_version": "scheduler.recovery-plan.v1",
        "recovery_plan_id": "plan-1",
        "world_id": world_id,
        "candidate_schedules": [
            {
                "candidate_id": "cand-1",
                "assignments": [
                    {"lot_id": lot_id, "visit_id": "VIS-1", "equipment_id": "EQ-1"}
                ],
            }
        ],
    }
    raw = json.dumps(plan, sort_keys=True, separators=(",", ":")).encode("utf-8")
    plan["content_digest"] = "sha256:" + hashlib.sha256(raw).hexdigest()
    report = ValidationReport(
        status=Status.VALID,
        validator_id=VALIDATOR_ID,
        validator_version=VALIDATOR_VERSION,
        checked_at=NOW,
        world_id=world_id,
        snapshot_revision=DIGEST_A,
        plan_id="plan-1",
        plan_content_digest=str(plan["content_digest"]),
        recommended_candidate_id="cand-1",
        plan_violations=(),
        candidates=(CandidateReport("cand-1", Status.VALID, ()),),
        unverified=(),
    )
    return build_bound_validation_evidence(
        evidence_id=evidence_id,
        report=report,
        plan_wire=plan,
        proposal_id="prop-1",
        schedule_id="sched-1",
        schedule_revision="sched-rev-1",
        world_id=world_id,
        run_id="run-1",
        branch_id="PRIMARY",
        source_revision_id=REV_FP,
        source_digest=DIGEST_A,
        canonical_lot_visit_pairs=frozenset({(lot_id, "VIS-1")}),
        canonical_equipment_ids=frozenset({"EQ-1"}),
    )


class _DummyConn:
    def __enter__(self) -> _DummyConn:
        return self

    def __exit__(self, *_: Any) -> None:
        return None

    def transaction(self):
        return nullcontext()

    def execute(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("DB should not be called on tampered pre-insert record")


def test_postgres_store_rejects_tampered_digest_before_db() -> None:
    rec = _record()
    tampered_payload = dict(rec.payload)
    tampered_payload["status"] = "INVALID"
    bad = type(rec)(
        evidence_id=rec.evidence_id,
        evidence_digest=rec.evidence_digest,
        world_id=rec.world_id,
        run_id=rec.run_id,
        branch_id=rec.branch_id,
        payload=tampered_payload,
    )
    store = PostgresValidationEvidenceStore(lambda: _DummyConn())  # type: ignore[arg-type]
    with pytest.raises(ValidationEvidenceConflict, match="EVIDENCE_DIGEST_MISMATCH"):
        store.save(bad)


@pytest.mark.integration
def test_postgres_validation_evidence_durability_concurrency_and_immutability() -> None:
    admin_dsn = os.environ.get("CAP_SCHEDULER_TEST_DATABASE_URL", "").strip()
    if not admin_dsn:
        pytest.skip("requires CAP_SCHEDULER_TEST_DATABASE_URL")

    with Connection[DictRow].connect(admin_dsn, row_factory=dict_row) as admin:
        for role, pw in (
            ("cap_sch_migrator", "mig_pw"),
            ("cap_sch_runtime", "run_pw"),
            ("cap_sch_reader", "read_pw"),
        ):
            exists = admin.execute(
                "SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = %s", (role,)
            ).fetchone()
            if not exists:
                admin.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(pw)
                    )
                )
        admin.execute(
            sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                sql.Identifier(admin.info.dbname), sql.Identifier("cap_sch_migrator")
            )
        )
        admin.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS scheduler AUTHORIZATION {}").format(
                sql.Identifier("cap_sch_migrator")
            )
        )
        admin.commit()

    # Build role DSNs from admin_dsn
    base_host = admin_dsn.split("@", 1)[1]
    mig_dsn = f"postgresql://cap_sch_migrator:mig_pw@{base_host}"
    run_dsn = f"postgresql://cap_sch_runtime:run_pw@{base_host}"
    read_dsn = f"postgresql://cap_sch_reader:read_pw@{base_host}"

    with (
        Connection[DictRow].connect(mig_dsn, row_factory=dict_row) as mig,
        mig.transaction(),
    ):
        migrate(mig, "cap_sch_runtime", reader_role="cap_sch_reader")
    with (
        Connection[DictRow].connect(mig_dsn, row_factory=dict_row) as mig,
        mig.transaction(),
    ):
        assert migrate(mig, "cap_sch_runtime", reader_role="cap_sch_reader") is False

    runtime_store = PostgresValidationEvidenceStore(open_connection_factory(run_dsn))
    reader_store = PostgresValidationEvidenceStore(open_connection_factory(read_dsn))

    rec1 = _record(evidence_id="ev-durable-1", lot_id="LOT-1")
    saved = runtime_store.save(rec1)
    assert saved.evidence_digest == rec1.evidence_digest

    # Idempotent duplicate save succeeds
    dup = runtime_store.save(rec1)
    assert dup.evidence_digest == rec1.evidence_digest

    # Conflicting overwrite with different digest is rejected
    rec_conflict = _record(evidence_id="ev-durable-1", lot_id="LOT-2")
    with pytest.raises(
        ValidationEvidenceConflict, match="EVIDENCE_IMMUTABILITY_CONFLICT"
    ):
        runtime_store.save(rec_conflict)

    # Fresh reader connection retrieval (simulating restart)
    loaded = reader_store.get(
        "ev-durable-1", world_id="DEMO-WORLD", run_id="run-1", branch_id="PRIMARY"
    )
    assert loaded.payload == rec1.payload

    # Context mismatch and missing checks
    with pytest.raises(
        ValidationEvidenceConflict, match="VALIDATION_EVIDENCE_CONTEXT_MISMATCH"
    ):
        reader_store.get(
            "ev-durable-1", world_id="OTHER-WORLD", run_id="run-1", branch_id="PRIMARY"
        )
    with pytest.raises(ValidationEvidenceNotFound):
        reader_store.get(
            "ev-missing", world_id="DEMO-WORLD", run_id="run-1", branch_id="PRIMARY"
        )

    # Least-privilege immutability: runtime cannot UPDATE or DELETE
    with (
        Connection[DictRow].connect(run_dsn, row_factory=dict_row) as run_conn,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        run_conn.execute(
            "DELETE FROM scheduler.schedule_validation_evidence WHERE evidence_id = %s",
            ("ev-durable-1",),
        )

    # Concurrent writers on same new evidence_id (one valid, one conflicting)
    rec_race_a = _record(evidence_id="ev-race-1", lot_id="LOT-A")
    rec_race_b = _record(evidence_id="ev-race-1", lot_id="LOT-B")

    def _write(r: Any) -> str:
        try:
            runtime_store.save(r)
            return "OK"
        except ValidationEvidenceConflict:
            return "CONFLICT"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(_write, [rec_race_a, rec_race_b]))
    assert results == ["CONFLICT", "OK"]

    # Rollback safety: aborted transaction leaves no evidence row
    with Connection[DictRow].connect(run_dsn, row_factory=dict_row) as conn:
        try:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO scheduler.schedule_validation_evidence ("
                    "  evidence_id, evidence_digest, world_id, run_id, branch_id, "
                    "  proposal_id, schedule_id, schedule_revision, "
                    "  source_revision_id, source_digest, status, payload_json"
                    ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)",
                    (
                        "ev-rollback-1",
                        rec1.evidence_digest,
                        "DEMO-WORLD",
                        "run-1",
                        "PRIMARY",
                        "prop-1",
                        "sched-1",
                        "sched-rev-1",
                        REV_FP,
                        DIGEST_A,
                        "VALID",
                        json.dumps(dict(rec1.payload)),
                    ),
                )
                raise RuntimeError("FORCE_ROLLBACK")
        except RuntimeError:
            pass
    with pytest.raises(ValidationEvidenceNotFound):
        reader_store.get(
            "ev-rollback-1", world_id="DEMO-WORLD", run_id="run-1", branch_id="PRIMARY"
        )
