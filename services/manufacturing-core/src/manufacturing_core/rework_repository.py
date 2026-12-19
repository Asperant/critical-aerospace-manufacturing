"""Internal relational history storage. Caller owns authorization/transaction.

No update/delete/upsert path, protected execution, or lifecycle mutation exists.
Route snapshots preserve historical versions without mutating current routes.
"""

import json
from typing import Protocol

import psycopg
from psycopg.rows import DictRow

from manufacturing_core.commands import CommandRejected
from manufacturing_core.domain import ManufacturingRoute, RouteVisit
from manufacturing_core.lifecycle import SerializedComponentLifecycle
from manufacturing_core.rework import (
    ComponentExecutionHistory,
    ExecutionSegment,
    ProcessExecutionRecord,
    ReworkCommandRecord,
    ReworkDirective,
    ReworkExecutionSegment,
)
from manufacturing_core.transitions import TransitionRejected, validate_rework


class _ApprovedTargetScope(Protocol):
    @property
    def component_id(self) -> str | None: ...

    @property
    def lot_id(self) -> str | None: ...


class _ApprovedReworkBinding(Protocol):
    @property
    def target_scope(self) -> _ApprovedTargetScope: ...

    @property
    def expected_revision(self) -> str: ...

    @property
    def world_id(self) -> str: ...

    @property
    def directive_id(self) -> str: ...

    @property
    def directive_revision(self) -> str: ...

    @property
    def route_visit_id(self) -> str: ...

    @property
    def operation_id(self) -> str: ...


class ReworkHistoryRepository:
    def __init__(self, connection: psycopg.Connection[DictRow]) -> None:
        self.connection = connection

    def _lock(self, component_id: str) -> None:
        # Serializes this component's create/append paths without granting UPDATE
        # on canonical component rows. Hash collisions only serialize more work.
        self.connection.execute(
            "SELECT pg_catalog.pg_advisory_xact_lock("
            "pg_catalog.hashtextextended('core.rework.history:' || %s, 0))",
            (component_id,),
        )

    def create(self, history: ComponentExecutionHistory) -> None:
        """Insert one complete initial history; an existing history is an error."""
        history = ComponentExecutionHistory.model_validate(history.model_dump())
        with self.connection.transaction():
            self._lock(history.component_id)
            self.connection.execute(
                "INSERT INTO core.rework_history (component_id) VALUES (%s)",
                (history.component_id,),
            )
            self._insert_segment(history.component_id, 0, history.original)
            for position, segment in enumerate(history.rework, 1):
                self._insert_segment(history.component_id, position, segment)

    def append_rework(
        self, component_id: str, segment: ReworkExecutionSegment
    ) -> ComponentExecutionHistory:
        """Append atomically after loading/validating the locked history prefix.

        Nested caller transactions use a savepoint. A failure cannot leave a
        directive, route snapshot or partial execution set behind. The caller's
        outer rollback still rolls back every successful append.
        """
        segment = ReworkExecutionSegment.model_validate(segment.model_dump())
        with self.connection.transaction():
            self._lock(component_id)
            history = self.get(component_id)
            if history is None:
                raise ValueError("component execution history does not exist")
            updated = history.append_rework(segment)
            self._insert_segment(component_id, len(updated.rework), segment)
            return updated

    def create_directive(self, directive: ReworkDirective) -> None:
        """Persist a directive independently of its later approved execution.

        The stored approval_state and policy_state are retained as provenance;
        this method makes no authorization decision and performs no route change.
        """
        directive = ReworkDirective.model_validate(directive.model_dump())
        with self.connection.transaction():
            self._lock(directive.component_id)
            history = self.get(directive.component_id)
            if history is None:
                raise ValueError("component execution history does not exist")
            execution_ids = {
                record.id
                for segment in (history.original, *history.rework)
                for record in segment.executions
            }
            if directive.origin_execution_id not in execution_ids:
                raise ValueError("directive origin must reference prior execution")
            if directive.return_visit_id not in {
                visit.id for visit in history.original.route.visits
            }:
                raise ValueError("directive return visit is not on original route")
            route = self.connection.execute(
                "SELECT revision FROM core.manufacturing_route WHERE id = %s",
                (directive.rework_route_id,),
            ).fetchone()
            if route is None or route["revision"] != directive.rework_route_revision:
                raise ValueError("directive rework route revision is not current")
            self._insert_directive(directive)

    def current_component_revision(self, component_id: str, lot_id: str) -> str | None:
        row = self.connection.execute(
            "SELECT c.revision FROM core.serialized_component c "
            "JOIN core.lot l ON l.id = c.lot_id "
            "WHERE c.id = %s AND c.lot_id = %s",
            (component_id, lot_id),
        ).fetchone()
        return None if row is None else row["revision"]

    def validate_approved_rework(
        self, binding: _ApprovedReworkBinding, *, expected_world_id: str
    ) -> tuple[str, str, str]:
        """Read-only preflight; append path repeats all checks under row locks."""
        component_id = binding.target_scope.component_id
        lot_id = binding.target_scope.lot_id
        expected_revision = binding.expected_revision
        if component_id is None or lot_id is None:
            raise CommandRejected(
                "TARGET_SCOPE_MISMATCH", "approved scope needs lot and component IDs"
            )
        if binding.world_id != expected_world_id:
            raise CommandRejected(
                "WORLD_MISMATCH", "approved world is not trusted scope"
            )
        target = self.connection.execute(
            "SELECT c.id, c.revision, c.lot_id FROM core.serialized_component c "
            "WHERE c.id = %s",
            (component_id,),
        ).fetchone()
        if target is None or target["lot_id"] != lot_id:
            raise CommandRejected(
                "TARGET_SCOPE_MISMATCH", "component is not in approved lot"
            )
        current_revision = target["revision"]
        if current_revision != expected_revision:
            raise CommandRejected("STALE", "expected component revision is not current")
        self._validate_component_rework_state(
            component_id, expected_revision=current_revision
        )
        directive = self._directive(binding.directive_id, component_id)
        self._validate_binding_directive(binding, directive)
        self._validate_route_context(directive)
        if self._directive_has_command(directive.id):
            raise CommandRejected(
                "DIRECTIVE_ALREADY_EXECUTED", "directive already has a Core command"
            )
        history = self.get(component_id)
        if history is None:
            raise CommandRejected("UNRESOLVED", "component genealogy is unavailable")
        self._validate_original_route_context(binding, history)
        execution_ids = {
            record.id
            for segment in (history.original, *history.rework)
            for record in segment.executions
        }
        if directive.origin_execution_id not in execution_ids:
            raise CommandRejected(
                "DIRECTIVE_ORIGIN_INVALID", "directive origin is not in genealogy"
            )
        if directive.return_visit_id not in {
            visit.id for visit in history.original.route.visits
        }:
            raise CommandRejected(
                "ROUTE_VISIT_INVALID", "return visit is not on original route"
            )
        original_visit = next(
            visit
            for visit in history.original.route.visits
            if visit.id == directive.return_visit_id
        )
        if original_visit.operation_class_id != binding.operation_id:
            raise CommandRejected(
                "ROUTE_OPERATION_MISMATCH",
                "approved operation differs from the original route visit",
            )
        return (
            current_revision,
            directive.rework_route_id,
            directive.rework_route_revision,
        )

    def append_approved_rework(
        self,
        binding: _ApprovedReworkBinding,
        record: ReworkCommandRecord,
        *,
        expected_world_id: str,
    ) -> None:
        """Append command/genealogy fact inside the caller's command transaction."""
        component_id = record.component_id
        with self.connection.transaction():
            self._lock(component_id)
            target = self.connection.execute(
                "SELECT c.id, c.revision, c.lot_id FROM core.serialized_component c "
                "WHERE c.id = %s FOR UPDATE",
                (component_id,),
            ).fetchone()
            if target is None or target["lot_id"] != record.lot_id:
                raise CommandRejected(
                    "TARGET_SCOPE_MISMATCH", "component is not in approved lot"
                )
            self._validate_component_rework_state(
                component_id,
                expected_revision=target["revision"],
                for_update=True,
            )
            self.connection.execute(
                "SELECT id FROM core.lot WHERE id = %s FOR UPDATE", (record.lot_id,)
            ).fetchone()
            current_revision, _, _ = self.validate_approved_rework(
                binding, expected_world_id=expected_world_id
            )
            if current_revision != record.target_revision:
                raise CommandRejected(
                    "STALE", "component revision changed during approval"
                )
            directive = self._directive(
                record.directive_id, component_id, for_update=True
            )
            self._validate_binding_directive(binding, directive)
            self._validate_route_context(directive)
            if self._directive_has_command(directive.id):
                raise CommandRejected(
                    "DIRECTIVE_ALREADY_EXECUTED", "directive already has a Core command"
                )
            history = self.get(component_id)
            if history is None:
                raise CommandRejected(
                    "UNRESOLVED", "component genealogy is unavailable"
                )
            enriched = record.model_copy(
                update={
                    "route_id": directive.rework_route_id,
                    "route_revision": directive.rework_route_revision,
                }
            )
            self._insert_rework_command(enriched)

    def approved_rework_commands(
        self, component_id: str
    ) -> tuple[ReworkCommandRecord, ...]:
        """Read the append-only approval/acceptance facts separately from v1 history."""
        rows = self.connection.execute(
            "SELECT * FROM core.rework_command WHERE component_id = %s "
            "ORDER BY accepted_at, command_id",
            (component_id,),
        ).fetchall()
        records = []
        for row in rows:
            row["approval_record_ids"] = tuple(row["approval_record_ids"])
            row["approver_ids"] = tuple(row["approver_ids"])
            records.append(ReworkCommandRecord.model_validate(row))
        return tuple(records)

    def _insert_segment(
        self, component_id: str, position: int, segment: ExecutionSegment
    ) -> None:
        directive_id = None
        if isinstance(segment, ReworkExecutionSegment):
            directive = segment.directive
            directive_id = directive.id
            self._insert_directive(directive)
        self.connection.execute(
            "INSERT INTO core.rework_segment "
            "(component_id, position, route_id, route_revision, directive_id) "
            "VALUES (%s, %s, %s, %s, %s)",
            (
                component_id,
                position,
                segment.route.id,
                segment.route.revision,
                directive_id,
            ),
        )
        for index, visit in enumerate(segment.route.visits):
            self.connection.execute(
                "INSERT INTO core.rework_route_visit "
                "(component_id, segment_position, position, id, revision, "
                "operation_class_id, equipment_id) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    component_id,
                    position,
                    index,
                    visit.id,
                    visit.revision,
                    visit.operation_class_id,
                    visit.equipment_id,
                ),
            )
        for index, record in enumerate(segment.executions):
            self.connection.execute(
                "INSERT INTO core.rework_execution "
                "(id, revision, component_id, segment_position, position, lot_id, "
                "route_visit_id, equipment_id, started_at, ended_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    record.id,
                    record.revision,
                    record.component_id,
                    position,
                    index,
                    record.lot_id,
                    record.route_visit_id,
                    record.equipment_id,
                    record.started_at,
                    record.ended_at,
                ),
            )

    def _insert_directive(self, directive: ReworkDirective) -> None:
        self.connection.execute(
            "INSERT INTO core.rework_directive "
            "(id, revision, component_id, reason, originating_inspection_id, "
            "origin_execution_id, return_visit_id, rework_route_id, "
            "rework_route_revision, related_defect_id, related_incident_id, "
            "current_rework_count, approval_state, policy_state) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                directive.id,
                directive.revision,
                directive.component_id,
                directive.reason,
                directive.originating_inspection_id,
                directive.origin_execution_id,
                directive.return_visit_id,
                directive.rework_route_id,
                directive.rework_route_revision,
                directive.related_defect_id,
                directive.related_incident_id,
                directive.current_rework_count,
                directive.approval_state,
                directive.policy_state,
            ),
        )

    def _directive(
        self, directive_id: str, component_id: str, *, for_update: bool = False
    ) -> ReworkDirective:
        suffix = " FOR UPDATE" if for_update else ""
        row = self.connection.execute(
            "SELECT * FROM core.rework_directive WHERE id = %s AND component_id = %s"
            + suffix,
            (directive_id, component_id),
        ).fetchone()
        if row is None:
            raise CommandRejected(
                "DIRECTIVE_NOT_FOUND", "approved directive does not exist"
            )
        row["current_rework_count"] = int(row["current_rework_count"])
        return ReworkDirective.model_validate(row)

    @staticmethod
    def _validate_binding_directive(
        binding: _ApprovedReworkBinding, directive: ReworkDirective
    ) -> None:
        if (
            binding.directive_id != directive.id
            or binding.directive_revision != directive.revision
            or binding.target_scope.component_id != directive.component_id
            or binding.route_visit_id != directive.return_visit_id
        ):
            raise CommandRejected(
                "DIRECTIVE_BINDING_MISMATCH", "directive differs from approved binding"
            )

    def _validate_route_context(self, directive: ReworkDirective) -> None:
        # Restricted Core runtime has SELECT/INSERT but no UPDATE grant on the
        # immutable route catalog; SELECT FOR SHARE would require UPDATE rights.
        route = self.connection.execute(
            "SELECT revision FROM core.manufacturing_route WHERE id = %s",
            (directive.rework_route_id,),
        ).fetchone()
        if route is None or route["revision"] != directive.rework_route_revision:
            raise CommandRejected(
                "STALE_ROUTE", "directive rework route revision is not current"
            )

    def _validate_original_route_context(
        self, binding: _ApprovedReworkBinding, history: ComponentExecutionHistory
    ) -> None:
        route = history.original.route
        current = self.connection.execute(
            "SELECT revision FROM core.manufacturing_route WHERE id = %s",
            (route.id,),
        ).fetchone()
        if current is None or current["revision"] != route.revision:
            raise CommandRejected(
                "STALE_ORIGINAL_ROUTE", "original route snapshot is not current"
            )
        visit_id = binding.route_visit_id
        snapshot_visit = next(
            (visit for visit in route.visits if visit.id == visit_id), None
        )
        visit = self.connection.execute(
            "SELECT revision, operation_class_id FROM core.route_visit "
            "WHERE route_id = %s AND id = %s",
            (route.id, visit_id),
        ).fetchone()
        if (
            snapshot_visit is None
            or visit is None
            or visit["revision"] != snapshot_visit.revision
            or visit["operation_class_id"] != snapshot_visit.operation_class_id
            or snapshot_visit.operation_class_id != binding.operation_id
        ):
            raise CommandRejected(
                "ROUTE_OPERATION_MISMATCH",
                "approved original-route visit or operation is no longer current",
            )

    def _validate_component_rework_state(
        self,
        component_id: str,
        *,
        expected_revision: str,
        for_update: bool = False,
    ) -> None:
        suffix = " FOR UPDATE" if for_update else ""
        row = self.connection.execute(
            "SELECT revision, lifecycle_state FROM core.serialized_component_state "
            "WHERE id = %s" + suffix,
            (component_id,),
        ).fetchone()
        if row is None:
            raise CommandRejected(
                "UNRESOLVED", "component lifecycle state is unavailable"
            )
        if row["revision"] != expected_revision:
            raise CommandRejected(
                "STALE", "component lifecycle revision is not current"
            )
        try:
            lifecycle = SerializedComponentLifecycle(row["lifecycle_state"])
            # The published request has no governed-reopen assertion. Completed
            # components therefore stay closed; SCRAPPED is always terminal.
            validate_rework(lifecycle, has_directive=True, governed_reopen=False)
        except ValueError as error:
            raise TransitionRejected(
                "LIFECYCLE_STATE_INVALID", "component lifecycle state is invalid"
            ) from error

    def _directive_has_command(self, directive_id: str) -> bool:
        return (
            self.connection.execute(
                "SELECT 1 FROM core.rework_command WHERE directive_id = %s",
                (directive_id,),
            ).fetchone()
            is not None
        )

    def _insert_rework_command(self, record: ReworkCommandRecord) -> None:
        self.connection.execute(
            "INSERT INTO core.rework_command "
            "(command_id, idempotency_key, approval_request_id, approval_binding, approval_record_ids, "
            "approver_ids, authenticated_consumer_id, binding_sha256, consumption_id, "
            "directive_id, directive_revision, proposal_id, proposal_revision, "
            "component_id, lot_id, target_revision, world_id, policy_version, expires_at, "
            "route_id, route_revision, route_visit_id, operation_id, requested_by, "
            "consumed_at, accepted_at) "
            "VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s, %s, %s, "
            "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                str(record.command_id),
                record.idempotency_key,
                record.approval_request_id,
                json.dumps(
                    record.approval_binding, ensure_ascii=False, allow_nan=False
                ),
                json.dumps(record.approval_record_ids),
                json.dumps(record.approver_ids),
                record.authenticated_consumer_id,
                record.binding_sha256,
                record.consumption_id,
                record.directive_id,
                record.directive_revision,
                record.proposal_id,
                record.proposal_revision,
                record.component_id,
                record.lot_id,
                record.target_revision,
                record.world_id,
                record.policy_version,
                record.expires_at,
                record.route_id,
                record.route_revision,
                record.route_visit_id,
                record.operation_id,
                record.requested_by,
                record.consumed_at,
                record.accepted_at,
            ),
        )

    def get(self, component_id: str) -> ComponentExecutionHistory | None:
        present = self.connection.execute(
            "SELECT component_id FROM core.rework_history WHERE component_id = %s",
            (component_id,),
        ).fetchone()
        if present is None:
            return None
        rows = self.connection.execute(
            "SELECT position, route_id, route_revision, directive_id "
            "FROM core.rework_segment WHERE component_id = %s ORDER BY position",
            (component_id,),
        ).fetchall()
        original: ExecutionSegment | None = None
        rework: list[ReworkExecutionSegment] = []
        for position, row in enumerate(rows):
            if row["position"] != position:
                raise ValueError("incomplete rework history positions")
            route_rows = self.connection.execute(
                "SELECT id, revision, operation_class_id, equipment_id "
                "FROM core.rework_route_visit "
                "WHERE component_id = %s AND segment_position = %s ORDER BY position",
                (component_id, position),
            ).fetchall()
            route = ManufacturingRoute(
                id=row["route_id"],
                revision=row["route_revision"],
                visits=tuple(
                    RouteVisit(route_id=row["route_id"], **visit)
                    for visit in route_rows
                ),
            )
            execution_rows = self.connection.execute(
                "SELECT id, revision, component_id, lot_id, route_visit_id, "
                "equipment_id, started_at, ended_at FROM core.rework_execution "
                "WHERE component_id = %s AND segment_position = %s ORDER BY position",
                (component_id, position),
            ).fetchall()
            executions = tuple(
                ProcessExecutionRecord.model_validate(r) for r in execution_rows
            )
            if position == 0:
                original = ExecutionSegment(route=route, executions=executions)
            else:
                directive = self.connection.execute(
                    "SELECT * FROM core.rework_directive WHERE id = %s AND component_id = %s",
                    (row["directive_id"], component_id),
                ).fetchone()
                if directive is None:
                    raise ValueError("rework directive is missing")
                directive["current_rework_count"] = int(
                    directive["current_rework_count"]
                )
                rework.append(
                    ReworkExecutionSegment(
                        route=route,
                        executions=executions,
                        directive=ReworkDirective.model_validate(directive),
                    )
                )
        if original is None:
            raise ValueError("original execution segment is missing")
        return ComponentExecutionHistory(
            component_id=component_id,
            original=original,
            rework=tuple(rework),
        )
