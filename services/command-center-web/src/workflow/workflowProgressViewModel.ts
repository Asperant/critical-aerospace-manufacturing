/**
 * Render-only projection of the read-only incident timeline for WP-UI-007.
 *
 * The BFF types a record's `outcome` only as an object or null, so the browser reads
 * it against the Automation `automation.outcome.v1` contract itself. An effect counts
 * as verified only for a contract-valid VERIFIED_SUCCESS that is bound to the same
 * world, action and command digest as its record. Anything absent, unrecognised,
 * malformed or contradictory stays unverified; no field is inferred or defaulted.
 */
import type {
  IncidentTimeline,
  IncidentTimelineEvent,
  IncidentTimelineRecord,
} from "../investigation/timelineClient";

export type OutcomeKind =
  | "VERIFIED_SUCCESS"
  | "ACCEPTED"
  | "UNKNOWN_VERIFY_REQUIRED"
  | "REJECTED"
  | "FAILED_KNOWN"
  | "CANCELED_BEFORE_EFFECT"
  | "ABSENT"
  | "UNSUPPORTED"
  | "MALFORMED"
  | "CONTRADICTORY";

export interface OutcomeView {
  kind: OutcomeKind;
  /** True only for a contract-valid, bound VERIFIED_SUCCESS with effect_verified. */
  verified: boolean;
  label: string;
  explanation: string;
  terminal: boolean | null;
  reasons: string[];
  attempts: number | null;
  coreOutcome: string | null;
  coreEventId: string | null;
  twinStatus: string | null;
}

export interface ExpectedOutcomeBinding {
  worldId: string;
  actionId: string;
  commandDigest: string;
}

export type SequenceStatus = "COMPLETE" | "INCOMPLETE" | "REPEATED";

export interface WorkflowEventView {
  sequence: number;
  occurredAt: string;
  /** Display data quality only; it never changes an outcome. */
  timeReadable: boolean;
  state: string;
  actorKind: string;
  summary: string;
  waitReason: string | null;
  evidenceRef: string | null;
}

export interface WorkflowRunView {
  key: string;
  workflowId: string;
  runId: string;
  actionId: string;
  /** In sequence order; in response order only when sequence numbers repeat. */
  events: WorkflowEventView[];
  /**
   * COMPLETE: sequence numbers are exactly 1..n. Only then is a latest state or
   * wait reason claimed; a gap or a repeat withholds both.
   */
  sequence: SequenceStatus;
  latestState: string | null;
  latestWaitReason: string | null;
  record: IncidentTimelineRecord | null;
  outcome: OutcomeView;
  /** Findings that make the run's history or binding untrustworthy. */
  issues: string[];
  /** The run's effect is verified: a verified outcome and no issue. */
  verified: boolean;
}

export interface WorkflowProgressView {
  worldId: string;
  correlationId: string;
  generatedAt: string;
  sources: string[];
  runs: WorkflowRunView[];
  verifiedRuns: number;
  /** No event and no record: absence of history, never evidence of an effect. */
  empty: boolean;
}

export class WorkflowBindingError extends Error {}

const OUTCOME_VERSION = "automation.outcome.v1";
const OUTCOME_KEYS = [
  "contract_version",
  "state",
  "terminal",
  "effect_verified",
  "reasons",
  "action_id",
  "world_id",
  "command_id",
  "idempotency_key",
  "command_digest",
  "core_outcome",
  "core_event_id",
  "twin_status",
  "attempts",
] as const;
const STATES: readonly Exclude<
  OutcomeKind,
  "ABSENT" | "UNSUPPORTED" | "MALFORMED" | "CONTRADICTORY"
>[] = [
  "ACCEPTED",
  "VERIFIED_SUCCESS",
  "REJECTED",
  "FAILED_KNOWN",
  "UNKNOWN_VERIFY_REQUIRED",
  "CANCELED_BEFORE_EFFECT",
];
const CORE_OUTCOMES = ["ACCEPTED", "REJECTED", "CONFLICT", "UNRESOLVED"];
const REASON = /^[A-Z][A-Z0-9_]*$/;
const TOKEN = /^\S+$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;

const LABELS: Record<OutcomeKind, [string, string]> = {
  VERIFIED_SUCCESS: [
    "Verified effect",
    "Core recorded the effect and the Twin verified it.",
  ],
  ACCEPTED: [
    "Accepted, not verified",
    "Core accepted the command. Acceptance is not a verified effect; the effect is still unverified.",
  ],
  UNKNOWN_VERIFY_REQUIRED: [
    "Unknown, verification required",
    "The effect is uncertain. It must be checked before anything is assumed; it is not a success.",
  ],
  REJECTED: ["Rejected", "Core rejected the command. No effect took place."],
  FAILED_KNOWN: [
    "Failed",
    "The action failed with a known cause. The effect is unverified.",
  ],
  CANCELED_BEFORE_EFFECT: [
    "Canceled before effect",
    "The action was canceled before any effect.",
  ],
  ABSENT: [
    "No outcome recorded",
    "No Automation outcome is recorded for this run. The effect is unverified.",
  ],
  UNSUPPORTED: [
    "Outcome not recognised",
    "The outcome uses a version or state this view does not know. The effect is unverified.",
  ],
  MALFORMED: [
    "Outcome malformed",
    "The outcome does not match the Automation outcome contract. The effect is unverified.",
  ],
  CONTRADICTORY: [
    "Outcome contradictory",
    "The outcome contradicts its contract or the record it belongs to. The effect is unverified.",
  ],
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isToken(value: unknown): value is string {
  return typeof value === "string" && TOKEN.test(value);
}

function nullableToken(value: unknown): value is string | null {
  return value === null || isToken(value);
}

function view(
  kind: OutcomeKind,
  fields: Partial<Omit<OutcomeView, "kind" | "verified" | "label">> = {},
): OutcomeView {
  const [label, explanation] = LABELS[kind];
  return {
    kind,
    verified: kind === "VERIFIED_SUCCESS",
    label,
    explanation,
    terminal: null,
    reasons: [],
    attempts: null,
    coreOutcome: null,
    coreEventId: null,
    twinStatus: null,
    ...fields,
  };
}

/** Read one record's outcome against automation.outcome.v1 and its record binding. */
export function classifyOutcome(
  raw: unknown,
  expected: ExpectedOutcomeBinding,
): OutcomeView {
  if (raw === null || raw === undefined) return view("ABSENT");
  if (!isRecord(raw)) return view("MALFORMED");
  const keys = Object.keys(raw);
  if (
    keys.length !== OUTCOME_KEYS.length ||
    !OUTCOME_KEYS.every((key) => key in raw)
  )
    return view("MALFORMED");
  if (typeof raw["contract_version"] !== "string") return view("MALFORMED");
  if (raw["contract_version"] !== OUTCOME_VERSION) return view("UNSUPPORTED");
  const state = raw["state"];
  if (typeof state !== "string") return view("MALFORMED");
  const known = STATES.find((item) => item === state);
  if (!known) return view("UNSUPPORTED");

  const reasons = raw["reasons"];
  const attempts = raw["attempts"];
  if (
    typeof raw["terminal"] !== "boolean" ||
    typeof raw["effect_verified"] !== "boolean" ||
    !Array.isArray(reasons) ||
    !reasons.every((r) => typeof r === "string" && REASON.test(r)) ||
    new Set(reasons).size !== reasons.length ||
    !isToken(raw["action_id"]) ||
    !isToken(raw["world_id"]) ||
    !isToken(raw["command_id"]) ||
    !isToken(raw["idempotency_key"]) ||
    typeof raw["command_digest"] !== "string" ||
    !DIGEST.test(raw["command_digest"]) ||
    !(
      raw["core_outcome"] === null ||
      (typeof raw["core_outcome"] === "string" &&
        CORE_OUTCOMES.includes(raw["core_outcome"]))
    ) ||
    !nullableToken(raw["core_event_id"]) ||
    !nullableToken(raw["twin_status"]) ||
    typeof attempts !== "number" ||
    !Number.isInteger(attempts) ||
    attempts < 0
  )
    return view("MALFORMED");

  const terminal = raw["terminal"];
  const verified = raw["effect_verified"];
  const text = reasons as string[];
  const coreOutcome = raw["core_outcome"];
  const coreEventId = raw["core_event_id"];
  const twinStatus = raw["twin_status"];
  const fields = {
    terminal,
    reasons: text,
    attempts,
    coreOutcome,
    coreEventId,
    twinStatus,
  };

  // The contract's own cross-field rules.
  const consistent =
    known === "VERIFIED_SUCCESS"
      ? verified &&
        terminal &&
        text.length === 0 &&
        coreEventId !== null &&
        twinStatus === "VERIFIED"
      : !verified &&
        (known === "ACCEPTED"
          ? !terminal && text.length === 0 && coreOutcome === "ACCEPTED"
          : terminal &&
            text.length >= 1 &&
            (known !== "REJECTED" || coreOutcome === "REJECTED"));
  const bound =
    raw["action_id"] === expected.actionId &&
    raw["world_id"] === expected.worldId &&
    raw["command_digest"] === expected.commandDigest;
  if (!consistent || !bound) return view("CONTRADICTORY");
  return view(known, fields);
}

function eventView(event: IncidentTimelineEvent): WorkflowEventView {
  return {
    sequence: event.sequence,
    occurredAt: event.occurred_at,
    timeReadable: !Number.isNaN(Date.parse(event.occurred_at)),
    state: event.state,
    actorKind: event.actor_kind,
    summary: event.summary,
    waitReason: event.wait_reason,
    evidenceRef: event.evidence_ref,
  };
}

/** Group a bound timeline into runs. Throws if it is not the requested lookup. */
export function toWorkflowProgressView(
  timeline: IncidentTimeline,
  requested: { worldId: string; correlationId: string },
): WorkflowProgressView {
  if (
    timeline.meta.world_id !== requested.worldId ||
    timeline.meta.correlation_id !== requested.correlationId
  )
    throw new WorkflowBindingError(
      "The response does not match the requested world and correlation.",
    );
  const order: string[] = [];
  const events = new Map<string, IncidentTimelineEvent[]>();
  const records = new Map<string, IncidentTimelineRecord[]>();
  const keyOf = (workflowId: string, runId: string) =>
    JSON.stringify([workflowId, runId]);
  for (const event of timeline.events) {
    const key = keyOf(event.workflow_id, event.run_id);
    if (!events.has(key) && !records.has(key)) order.push(key);
    events.set(key, [...(events.get(key) ?? []), event]);
  }
  for (const record of timeline.records) {
    const key = keyOf(record.workflow_id, record.run_id);
    if (!events.has(key) && !records.has(key)) order.push(key);
    records.set(key, [...(records.get(key) ?? []), record]);
  }

  const runs = order.map((key): WorkflowRunView => {
    const runEvents = events.get(key) ?? [];
    const runRecords = records.get(key) ?? [];
    const [workflowId, runId] = JSON.parse(key) as [string, string];
    const record = runRecords.length === 1 ? (runRecords[0] ?? null) : null;
    const issues: string[] = [];
    const actions = new Set([
      ...runEvents.map((event) => event.action_id),
      ...runRecords.map((item) => item.action_id),
    ]);
    if (actions.size > 1)
      issues.push("The events and records of this run name different actions.");
    if (runRecords.length > 1)
      issues.push("More than one record claims this run.");
    // The response is ordered by timestamp, which the contracts do not tie to the
    // run's own order, and timestamps are never compared here. Progress is read by
    // sequence; a latest state needs sequence numbers that are exactly 1..n.
    const ordered = [...runEvents].sort((a, b) => a.sequence - b.sequence);
    const repeated =
      new Set(ordered.map((event) => event.sequence)).size !== ordered.length;
    const complete =
      !repeated &&
      ordered.every((event, index) => event.sequence === index + 1);
    const sequence: SequenceStatus = repeated
      ? "REPEATED"
      : complete
        ? "COMPLETE"
        : "INCOMPLETE";
    if (repeated)
      issues.push(
        "Event sequence numbers repeat, so the order of this run is not established.",
      );
    else if (!complete)
      issues.push(
        "Event sequence numbers are not contiguous from 1; the history may be incomplete.",
      );
    if (!record && runRecords.length === 0)
      issues.push("No action record is linked to this run.");
    const actionId = [...actions][0] ?? "";
    const claimed = record
      ? classifyOutcome(record.outcome, {
          worldId: timeline.meta.world_id,
          actionId: record.action_id,
          commandDigest: record.command_digest,
        })
      : view("ABSENT");
    // A verified claim does not survive a run whose own history contradicts it.
    const outcome =
      claimed.verified && issues.length > 0 ? view("CONTRADICTORY") : claimed;
    const shown = repeated ? runEvents : ordered;
    const latest = complete ? ordered[ordered.length - 1] : undefined;
    return {
      key,
      workflowId,
      runId,
      actionId,
      events: shown.map(eventView),
      sequence,
      latestState: latest?.state ?? null,
      latestWaitReason: latest?.wait_reason ?? null,
      record,
      outcome,
      issues,
      verified: outcome.verified,
    };
  });
  return {
    worldId: timeline.meta.world_id,
    correlationId: timeline.meta.correlation_id,
    generatedAt: timeline.meta.generated_at,
    sources: timeline.meta.sources,
    runs,
    verifiedRuns: runs.filter((run) => run.verified).length,
    empty: timeline.events.length === 0 && timeline.records.length === 0,
  };
}
