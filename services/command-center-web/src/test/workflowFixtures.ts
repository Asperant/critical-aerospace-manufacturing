import type {
  IncidentTimeline,
  IncidentTimelineEvent,
  IncidentTimelineRecord,
} from "../investigation/timelineClient";

export type Raw = Record<string, unknown>;

export const DIGEST = `sha256:${"a".repeat(64)}`;

/** automation.outcome.v1 documents, one valid shape per state. */
export function outcome(state: string, changes: Raw = {}): Raw {
  const base: Raw = {
    contract_version: "automation.outcome.v1",
    state,
    terminal: true,
    effect_verified: false,
    reasons: ["CORE_EFFECT_NOT_FOUND"],
    action_id: "act-1",
    world_id: "W-1",
    command_id: "11111111-1111-4111-8111-111111111111",
    idempotency_key: "auto-action-001",
    command_digest: DIGEST,
    core_outcome: "UNRESOLVED",
    core_event_id: null,
    twin_status: null,
    attempts: 3,
  };
  const byState: Record<string, Raw> = {
    VERIFIED_SUCCESS: {
      effect_verified: true,
      reasons: [],
      core_outcome: "ACCEPTED",
      core_event_id: "evt-0001",
      twin_status: "VERIFIED",
      attempts: 1,
    },
    ACCEPTED: {
      terminal: false,
      reasons: [],
      core_outcome: "ACCEPTED",
      attempts: 0,
    },
    REJECTED: { reasons: ["POLICY_REJECTED"], core_outcome: "REJECTED" },
  };
  return { ...base, ...byState[state], ...changes };
}

export function event(
  sequence: number,
  changes: Partial<IncidentTimelineEvent> = {},
): IncidentTimelineEvent {
  return {
    occurred_at: `2026-12-24T10:00:0${sequence}Z`,
    source: "automation-service",
    workflow_id: "wf-1",
    run_id: "run-1",
    action_id: "act-1",
    sequence,
    state: sequence === 1 ? "WAITING_FOR_APPROVAL" : "COMPLETED",
    wait_reason: sequence === 1 ? "APPROVAL" : null,
    actor_kind: "WORKFLOW",
    summary: `step ${sequence}`,
    evidence_ref: null,
    ...changes,
  };
}

export function record(
  changes: Partial<IncidentTimelineRecord> = {},
): IncidentTimelineRecord {
  return {
    workflow_id: "wf-1",
    run_id: "run-1",
    action_id: "act-1",
    content_digest: `sha256:${"c".repeat(64)}`,
    proposal_id: "prop-1",
    proposal_revision: "r1",
    plan_id: "plan-1",
    approval_request_id: "apr-1",
    command_digest: DIGEST,
    outcome: outcome("VERIFIED_SUCCESS"),
    ...changes,
  };
}

export function timeline(
  events: IncidentTimelineEvent[],
  records: IncidentTimelineRecord[],
  meta: Partial<IncidentTimeline["meta"]> = {},
): IncidentTimeline {
  return {
    contract_version: "bff.incident-timeline.v1",
    projection_authority: "READ_ONLY_COMPOSITION",
    meta: {
      generated_at: "2026-12-24T10:05:00Z",
      world_id: "W-1",
      correlation_id: "C-1",
      request_correlation_id: "REQ-1",
      sources: ["automation-service"],
      ...meta,
    },
    events,
    records,
  };
}
