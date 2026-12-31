"""The real producers E2E-01 needs, as canonical nodes and owning work packages.

Taken from the E2E-01 entry edges DEP-178..187 (docs/05; DEP-177 is the M2 contract
readiness milestone, checked by preflight), the Item 67 participating components,
the node registry and the WP cards (docs/04). ``contract`` names the published contract a real driver would use; ``None``
means no published contract exists for that boundary yet. A row says what is needed,
not that it is ready.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Producer:
    capability: str
    node: str
    work_packages: str
    owner: str
    contract: str | None
    edge: str | None = None


PRODUCERS: tuple[Producer, ...] = (
    Producer("postgresql", "DN-RT-PG", "platform runtime", "Yavuz", None),
    Producer("event_broker", "DN-RT-NATS", "platform runtime", "Yavuz", None),
    Producer("artifact_storage", "DN-RT-OBJ", "platform runtime", "Yavuz", None),
    Producer("bff_api", "DN-UI-BFFCON", "WP-UI-001", "Asrın", None),
    Producer("identity", "DN-RT-IDP", "WP-HITL-004 WP-SEC-001", "Yavuz", None),
    Producer("workflow_runtime", "DN-RT-TEMPORAL", "platform runtime", "Yavuz", None),
    Producer("tracing", "DN-RT-OBS", "WP-OBS-001..006", "Yavuz", None),
    Producer("artifact_contract", "DN-VIS-ARTCON", "Vision", "Selman", None),
    Producer(
        "oracle_isolation",
        "DN-SIM-ORACLE",
        "WP-SIM-005",
        "Batu",
        None,
        "DEP-187",
    ),
    Producer(
        "effect_verification",
        "DN-AUTO-VERIFY",
        "WP-AUTO-005",
        "Batu",
        None,
        "DEP-185",
    ),
    Producer(
        "simulator_execution",
        "DN-SIM-COREINT",
        "WP-CORE-008 WP-TEST-003",
        "Batu",
        "simulator.dispatch-intake.v1",
    ),
    Producer(
        "core_command",
        "DN-CORE-CMDEXEC",
        "WP-CORE-003 WP-CORE-006",
        "Asrın",
        "core.operational-command.v1",
    ),
    Producer("event_spine", "DN-EVT-SPINE", "WP-EVT-003 WP-EVT-004", "Asrın", None),
    Producer("twin_projection", "DN-TWIN-PROJ", "WP-TWIN-002..005", "Asrın", None),
    Producer(
        "vision_serving",
        "DN-VIS-SERVING",
        "WP-VIS-001 WP-VIS-005 WP-VIS-007..009",
        "Selman",
        "vision.inspection-observation.v1",
        "DEP-178",
    ),
    Producer(
        "ai_triage",
        "DN-AI-RCA",
        "WP-AI-003 WP-AI-006 WP-AI-007",
        "Asrın",
        None,
        "DEP-179",
    ),
    Producer(
        "scheduler_planner",
        "DN-SCH-PLANCON",
        "WP-SCH-002",
        "Batu",
        "scheduler.recovery-plan.v1",
        "DEP-180",
    ),
    Producer(
        "plan_validator",
        "DN-SCH-VALID",
        "WP-VALID-001 WP-VALID-002",
        "Batu",
        "scheduler.schedule-validation-evidence.v1",
        "DEP-181",
    ),
    Producer(
        "hitl_approval",
        "DN-HITL-APPROVAL",
        "WP-HITL-002 WP-HITL-003 WP-HITL-005..007",
        "Asrın",
        None,
        "DEP-182",
    ),
    Producer(
        "durable_automation",
        "DN-AUTO-DURABLE",
        "WP-AUTO-001 WP-AUTO-002 WP-AUTO-006",
        "Batu",
        None,
        "DEP-183",
    ),
    Producer(
        "protected_execution",
        "DN-AUTO-EXEC",
        "WP-AUTO-003 WP-AUTO-007",
        "Batu",
        "core.operational-command.v1",
        "DEP-184",
    ),
    Producer(
        "command_center",
        "DN-UI-APPROVAL",
        "WP-UI-006",
        "Asrın",
        None,
        "DEP-186",
    ),
)
