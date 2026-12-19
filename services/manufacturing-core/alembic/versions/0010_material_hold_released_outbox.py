"""WP-CORE-005 material-hold release event in the transactional outbox."""

from pathlib import Path

import sqlalchemy as sa
from alembic import op

# Alembic stores this identifier in its standard VARCHAR(32) version column.
revision = "0010_hold_release_event"
ledger_version = "0010_material_hold_released_outbox"
down_revision = "0009_schedule_activation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source_path = (
        Path(__file__).parents[2]
        / "src/manufacturing_core/migrations/0010_material_hold_released_outbox.sql"
    )
    source = source_path.read_text(encoding="utf-8")
    connection = op.get_bind()
    for statement in source.split(";\n"):
        statement = statement.strip()
        if statement:
            connection.exec_driver_sql(statement)
    digest = __import__("hashlib").sha256(source.encode()).hexdigest()
    runtime_role = op.get_context().opts.get("runtime_role")
    if not isinstance(runtime_role, str) or not runtime_role.strip():
        raise RuntimeError("explicit runtime role required for Core migration")
    connection.execute(
        sa.text(
            "INSERT INTO core.schema_migration(version, sha256, runtime_role) "
            "VALUES (:version, :sha256, :runtime_role)"
        ),
        {
            "version": ledger_version,
            "sha256": digest,
            "runtime_role": runtime_role,
        },
    )


def downgrade() -> None:
    raise RuntimeError(
        "Core migrations are forward-only; restore from a controlled backup"
    )
