"""Read-only Digital Twin projection primitives."""

from .effect_verification import (
    EFFECT_VERIFICATION_READ,
    CanonicalCoreEffect,
    ConvergenceAssertionError,
    EffectRunVerification,
    EffectStatus,
    EffectVerificationAPI,
    EffectVerificationError,
    EffectVerificationResult,
    TwinEffectProjection,
    assert_run_converged,
)
from .facility_snapshot import FacilitySnapshotError, FacilitySnapshotStore
from .postgres_projection import PostgresProjectionStore
from .projector import (
    AdmissionError,
    ApplyResult,
    ProjectionEvent,
    ProjectionGap,
    ProjectionOrderError,
    ProjectionState,
    Projector,
)
from .scheduling_snapshot import (
    SCHEDULING_SNAPSHOT_READ,
    ReadScopeDenied,
    SnapshotQueryError,
    TwinQueryAPI,
    TwinReadContext,
)

__all__ = [
    "AdmissionError",
    "ApplyResult",
    "CanonicalCoreEffect",
    "ConvergenceAssertionError",
    "EFFECT_VERIFICATION_READ",
    "FacilitySnapshotError",
    "FacilitySnapshotStore",
    "EffectRunVerification",
    "EffectStatus",
    "EffectVerificationAPI",
    "EffectVerificationError",
    "EffectVerificationResult",
    "ProjectionEvent",
    "ProjectionGap",
    "ProjectionOrderError",
    "ProjectionState",
    "PostgresProjectionStore",
    "Projector",
    "SCHEDULING_SNAPSHOT_READ",
    "ReadScopeDenied",
    "SnapshotQueryError",
    "TwinQueryAPI",
    "TwinReadContext",
    "TwinEffectProjection",
    "assert_run_converged",
]
