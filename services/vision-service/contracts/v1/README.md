# Vision InspectionObservation v1

| Registry field | Declaration |
|---|---|
| Contract ID / version | `vision.inspection-observation.v1` / v1 (EVT-InspectionObservation-v1) |
| Type / semantics | EVENT payload; asynchronous; carried in cap `event-envelope.v1` |
| Semantic owner / producer | Selman Özdemir / vision-service only |
| Intended consumers | AI/RCA evidence intake, Digital Twin projection, Core quality normalization |
| Output schema | `inspection-observation.v1.schema.json` |
| Fixtures | `inspection-observation.{defect-candidates,no-defect-candidates,not-evaluated,degraded-input}.json` |
| Authority | Vision perception evidence only; no quality disposition, hold, root-cause or acceptance authority |
| Status / dependency | Published by WP-VIS-001 slice 1. Registering it is not a readiness declaration for DN-VIS-OBSCON or DN-VIS-ARTCON |
| Security | Internal inspection metadata; no image bytes, storage keys, signed URLs, credentials or Oracle labels |
| Deprecation | None; initial version |

## Meaning

An observation is immutable perception evidence for one inspection-image artifact
version: defect candidates with localization, mask reference, class confidence,
anomaly score, open-set decision and the pipeline identity that produced them.
It is **not** the IC-VIS-002 `InspectionResult`. Core normalizes one or more
observations (and any attributed human review) into that separate domain result
and alone owns canonical quality and manufacturing transitions. A re-run or a
human review is a new observation with a new `observation_id`, never an edit.

## Consumed identities

| Field | Source contract | Source field |
|---|---|---|
| `subject.lot_id`, `subject.lot_revision` | `core.order-query.v1` | `Lot.id`, `Lot.revision` |
| `subject.serialized_component_id`, `subject.serialized_component_revision` | `core.order-query.v1` | `SerializedComponent.id`, `SerializedComponent.revision` (its `lot_id` equals `subject.lot_id`) |
| `subject.route_visit_id` | `core.order-query.v1` | `RouteVisit.id` |

## Authenticated immutable observation reads (CHG-120)

`vision.inspection-observation-query.v1` exposes one already persisted immutable
observation through the Vision read boundary. The service requires the dedicated
`cap-simulator-history-vision-reader` identity, `vision-service` audience and the
sole `vision:inspection-observation:read` scope. Each read pins observation ID and
contract revision, component ID/revision, route visit, world, simulation run and
branch, and returns the Vision pipeline identity with inference start/completion
times. Image bytes, Oracle state, inspection disposition and labels are excluded.

The v1 observation itself has no operation identity field. M3 therefore obtains the
operation ID and revision independently from the canonical Core/Simulator
route-visit history and accepts a join only when the exact route visit and revision
correspond. Vision does not infer an operation from route ordering, and a missing
operation binding fails the M3 join.
| `source_artifact`, `defects[].mask_artifact` | `cap.artifact-ref/v1` | `artifact_id`, `version`, `artifact_type`, `checksum` |
| `context` | `cap.artifact-ref/v1` | `context.world_id`, `context.simulation_run_id`, `context.branch_id` (`world_id` required) |

Core identities and revisions are opaque nonblank strings, preserved unchanged.
The revision is the one named by the inspection request; it is not a freshness
proof. A distinct `route_visit_id` keeps a re-entrant reinspection after rework
distinguishable from the first inspection. Artifacts are referenced by identity
and checksum only; storage location remains a transport detail of the artifact
service.

## Rules enforced by the schema

- `outcome` is `DEFECT_CANDIDATES` (at least one candidate), `NO_DEFECT_CANDIDATES`
  (none) or `NOT_EVALUATED`. `INVALID_INPUT` data quality forces `NOT_EVALUATED`
  with no candidates and no anomaly score: an input that could not be evaluated is
  never reported as "no defect".
- A non-`VALID` data-quality status names at least one flag; `VALID` names none.
- `open_set_decision` follows the 02 open-set rule: `KNOWN_CLASS`,
  `KNOWN_CLASS_REVIEW_REQUIRED`, `UNKNOWN_REVIEW_REQUIRED`, `LOW_CONFIDENCE_REVIEW`.
  `class_label` is null exactly for `UNKNOWN_REVIEW_REQUIRED`. Any non-`KNOWN_CLASS`
  candidate forces `review_required: true`. No decision is named "accepted":
  Vision never performs quality acceptance.
- `confidence_calibration` states whether confidences are calibrated; v1 producers
  before WP-VIS-005 emit `UNCALIBRATED`.
- `pipeline_identity` carries ModelVersion(s), PreprocessingVersion,
  ThresholdPolicyVersion and OutputSchemaVersion (02 VIS-E11).
  `BASELINE_ALGORITHM` marks the simple generic algorithm permitted before
  promoted ModelPackages exist (05 DEP-059, F2).
- Every object is closed (`additionalProperties: false`), so Oracle, ground-truth
  or authority fields cannot be added to a valid payload.

Rules JSON Schema cannot express are checked by the contract tests: unique
`defect_id` values and `completed_at` not earlier than `started_at`.

## Fixtures

Fixtures are deterministic **SYNTHETIC TEST** examples, not factory or real
inspection observations. They reuse the Core `order-query.reentrant.json`
identities and the `cap.artifact-ref/v1` example artifact so consumers can check
cross-contract references. Scores and labels are illustrative values, not model
results.

## Not in this version

The inspection request consumer, artifact fetch, preprocessing, inference worker,
broker subject binding, persistence and runtime publication are later WP-VIS-001
slices. Spatial pattern, embedding and cluster references (WP-VIS-006) and
human-review observations are not part of v1; they require a governed contract
change.

# Vision DefectPattern v1 and DefectCluster v1 (IC-VIS-004 / IC-VIS-005)

| Registry field | `vision.defect-pattern.v1` | `vision.defect-cluster.v1` |
|---|---|---|
| Event | `DefectPatternDetected.v1` | `DefectClusterUpdated.v1` |
| Schema / fixtures | `defect-pattern.v1.schema.json`; `defect-pattern.{local-cluster,random,not-evaluated}.json` | `defect-cluster.v1.schema.json`; `defect-cluster.local-cluster.json` |
| Producer / owner | vision-service only / Selman Özdemir | same |
| Partition key | `subject.serialized_component_id` | `cluster_id` |
| Authority | Vision perception evidence only; no excursion, hold, disposition, root cause or acceptance | same |
| Status | Published by WP-VIS-006 | same |

- A **DefectPattern** is derived from exactly one InspectionObservation v1. Its
  coordinates are that observation's IMAGE_NORMALIZED frame of one view
  (`IMAGE_NORMALIZED_SINGLE_VIEW`). v1 does not register several views onto a
  component model. Subject, context, artifact and pipeline identity are copied
  unchanged. `pattern_id` derives from the observation id and the
  SpatialPolicyVersion, so re-analysis is idempotent.
- The v1 `pattern_class` values are `NO_DEFECT_CANDIDATES`, `RANDOM`,
  `LOCAL_CLUSTER`, `RING`, `LINEAR_SCRATCH`, `MIXED`, `UNKNOWN_PATTERN` and
  `NOT_EVALUATED`. 02 marks these names as non-final.
  - `RANDOM` and `NO_DEFECT_CANDIDATES` are explicit no-structure results.
  - `NOT_EVALUATED` is never reported as no defect.
  - `UNKNOWN_PATTERN` and `NOT_EVALUATED` force `review_required`.
- A **DefectCluster** links patterns of the same structured or unknown class
  (embedding cosine ≥ policy) within one world and time window. It covers at least
  two distinct serialized components.
  - RANDOM and no-defect maps are never clustered.
  - Each event is the full membership snapshot. `cluster_id` derives from the
    earliest member and stays stable while the cluster grows.
- Producer code is `vision_service.spatial`. Parameters live in a
  SpatialPolicyVersion under `services/vision-service/spatial-policies/`, checked
  in CI.
