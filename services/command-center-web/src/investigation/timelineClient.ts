import { fetchWithDeadline } from "../http/fetchWithDeadline";

export interface IncidentTimelineEvent {
  occurred_at: string;
  source: string;
  workflow_id: string;
  run_id: string;
  action_id: string;
  sequence: number;
  state: string;
  wait_reason: string | null;
  actor_kind: string;
  summary: string;
  evidence_ref: string | null;
}

export interface IncidentTimelineRecord {
  workflow_id: string;
  run_id: string;
  action_id: string;
  content_digest: string;
  proposal_id: string;
  proposal_revision: string;
  plan_id: string;
  approval_request_id: string | null;
  command_digest: string;
  outcome: Record<string, unknown> | null;
}

export interface IncidentTimeline {
  contract_version: "bff.incident-timeline.v1";
  projection_authority: "READ_ONLY_COMPOSITION";
  meta: {
    generated_at: string;
    world_id: string;
    correlation_id: string;
    request_correlation_id: string;
    sources: string[];
  };
  events: IncidentTimelineEvent[];
  records: IncidentTimelineRecord[];
}

export class IncidentTimelineError extends Error {
  constructor(
    message: string,
    readonly status?: number,
  ) {
    super(message);
  }
}

const TIMELINE_URL = "/v1/incidents/timeline";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim() !== "";
}

function isTimeline(value: unknown): value is IncidentTimeline {
  if (
    !isRecord(value) ||
    value["contract_version"] !== "bff.incident-timeline.v1"
  )
    return false;
  const meta = value["meta"];
  const events = value["events"];
  const records = value["records"];
  return (
    value["projection_authority"] === "READ_ONLY_COMPOSITION" &&
    isRecord(meta) &&
    isText(meta["generated_at"]) &&
    isText(meta["world_id"]) &&
    isText(meta["correlation_id"]) &&
    isText(meta["request_correlation_id"]) &&
    Array.isArray(meta["sources"]) &&
    meta["sources"].every(isText) &&
    Array.isArray(events) &&
    events.every(
      (event) =>
        isRecord(event) &&
        isText(event["occurred_at"]) &&
        isText(event["source"]) &&
        isText(event["workflow_id"]) &&
        isText(event["run_id"]) &&
        isText(event["action_id"]) &&
        Number.isInteger(event["sequence"]) &&
        isText(event["state"]) &&
        (event["wait_reason"] === null || isText(event["wait_reason"])) &&
        isText(event["actor_kind"]) &&
        isText(event["summary"]) &&
        (event["evidence_ref"] === null || isText(event["evidence_ref"])),
    ) &&
    Array.isArray(records) &&
    records.every(
      (record) =>
        isRecord(record) &&
        isText(record["workflow_id"]) &&
        isText(record["run_id"]) &&
        isText(record["action_id"]) &&
        isText(record["content_digest"]) &&
        isText(record["proposal_id"]) &&
        isText(record["proposal_revision"]) &&
        isText(record["plan_id"]) &&
        (record["approval_request_id"] === null ||
          isText(record["approval_request_id"])) &&
        isText(record["command_digest"]) &&
        (record["outcome"] === null || isRecord(record["outcome"])),
    )
  );
}

export async function fetchIncidentTimeline(
  worldId: string,
  correlationId: string,
  signal: AbortSignal,
  fetchImpl: typeof fetch = fetch,
): Promise<IncidentTimeline> {
  if (!worldId.trim() || !correlationId.trim())
    throw new IncidentTimelineError("World and correlation IDs are required.");
  const query = new URLSearchParams({
    world_id: worldId,
    correlation_id: correlationId,
  });
  const url = `${TIMELINE_URL}?${query.toString()}`;
  let response: Response;
  try {
    response = await fetchWithDeadline(
      url,
      {
        credentials: "include",
        cache: "no-store",
        headers: { Accept: "application/json" },
        signal,
      },
      fetchImpl,
    );
  } catch (error) {
    if (signal.aborted) throw error;
    throw new IncidentTimelineError(
      "The incident timeline service could not be reached.",
    );
  }
  if (response.status !== 200) {
    if (response.status === 401)
      throw new IncidentTimelineError("Your session has expired.", 401);
    if (response.status === 503)
      throw new IncidentTimelineError(
        "A required history source is unavailable.",
        503,
      );
    throw new IncidentTimelineError(
      `Incident timeline request failed (${response.status}).`,
      response.status,
    );
  }
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    throw new IncidentTimelineError(
      "The incident timeline response was not JSON.",
    );
  }
  if (
    !isTimeline(body) ||
    body.meta.world_id !== worldId ||
    body.meta.correlation_id !== correlationId
  )
    throw new IncidentTimelineError(
      "The incident timeline response does not match the requested binding.",
    );
  return body;
}
