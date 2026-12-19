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
from .scheduling_snapshot_http import (
    ROUTE_PATH as TWIN_SCHEDULING_SNAPSHOT_ROUTE,
)
from .scheduling_snapshot_http import (
    BoundTwinSchedulingSnapshotQueryV1,
    TrustedTwinQueryContextV1,
    TwinQueryBindingError,
    TwinSchedulingSnapshotQueryRequestV1,
    bind_twin_scheduling_snapshot_query_v1,
    execute_twin_scheduling_snapshot_query_v1,
)
from .scheduling_snapshot_provider import (
    CoreSchedulingFactsSource,
    PostgresSchedulingSnapshotProvider,
    SchedulingSnapshotProviderError,
    build_scheduling_snapshot_v1,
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
    "CoreSchedulingFactsSource",
    "PostgresSchedulingSnapshotProvider",
    "SchedulingSnapshotProviderError",
    "build_scheduling_snapshot_v1",
    "BoundTwinSchedulingSnapshotQueryV1",
    "TWIN_SCHEDULING_SNAPSHOT_ROUTE",
    "TwinQueryBindingError",
    "TwinSchedulingSnapshotQueryRequestV1",
    "TrustedTwinQueryContextV1",
    "bind_twin_scheduling_snapshot_query_v1",
    "execute_twin_scheduling_snapshot_query_v1",
    "TwinEffectProjection",
    "assert_run_converged",
]
