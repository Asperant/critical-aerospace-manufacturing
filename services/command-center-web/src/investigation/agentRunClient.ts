import { fetchWithDeadline } from "../http/fetchWithDeadline";

const AGENT_RUN_URL = "/v1/ai/agent-runs";

export interface AgentRunBinding {
  agentRunId: string;
  runId: string;
  branchId: string;
}

export interface AgentRunQueryResponse {
  schema_version: "ai.application-run.v1";
  agent_run_id: string;
  state: "COMPLETED" | "FAILED" | "AUTHORIZATION_BLOCKED" | "BUDGET_EXCEEDED";
  state_history: string[];
  policy_version: string;
  request_digest: string;
  output?: unknown;
  toolset_version?: string;
  failure_code?: string | null;
  idempotent_replay?: boolean;
}

export class AgentRunReadError extends Error {
  constructor(
    message: string,
    readonly kind:
      | "unauthenticated"
      | "forbidden"
      | "not-found"
      | "in-progress"
      | "unavailable",
  ) {
    super(message);
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim() !== "";
}

function isAgentRunResponse(
  value: unknown,
  expectedAgentRunId: string,
): value is AgentRunQueryResponse {
  return (
    isRecord(value) &&
    value.schema_version === "ai.application-run.v1" &&
    value.agent_run_id === expectedAgentRunId &&
    [
      "COMPLETED",
      "FAILED",
      "AUTHORIZATION_BLOCKED",
      "BUDGET_EXCEEDED",
    ].includes(String(value.state)) &&
    Array.isArray(value.state_history) &&
    value.state_history.every(isText) &&
    isText(value.policy_version) &&
    /^[a-f0-9]{64}$/.test(String(value.request_digest)) &&
    (value.output === undefined ||
      value.output === null ||
      isRecord(value.output))
  );
}

/** Read a persisted AgentRun through the session-authenticated BFF boundary. */
export async function readAiAgentRun(
  binding: AgentRunBinding,
  signal: AbortSignal,
): Promise<AgentRunQueryResponse> {
  if (
    !isText(binding.agentRunId) ||
    !isText(binding.runId) ||
    !isText(binding.branchId)
  ) {
    throw new AgentRunReadError(
      "A persisted run requires an AgentRun, simulation run, and branch binding.",
      "unavailable",
    );
  }

  const query = new URLSearchParams({
    run_id: binding.runId,
    branch_id: binding.branchId,
  });
  const url = `${AGENT_RUN_URL}/${encodeURIComponent(binding.agentRunId)}?${query.toString()}`;
  let response: Response;
  try {
    response = await fetchWithDeadline(url, {
      credentials: "include",
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal,
    });
  } catch (error) {
    if (signal.aborted) throw error;
    throw new AgentRunReadError(
      "The persisted AI run could not be read.",
      "unavailable",
    );
  }

  if (response.status === 401)
    throw new AgentRunReadError("Your session has expired.", "unauthenticated");
  if (response.status === 403)
    throw new AgentRunReadError(
      "This run is not available to this session.",
      "forbidden",
    );
  if (response.status === 404)
    throw new AgentRunReadError(
      "The persisted run was not found.",
      "not-found",
    );
  if (response.status === 409)
    throw new AgentRunReadError(
      "The persisted run is still in progress.",
      "in-progress",
    );
  if (!response.ok)
    throw new AgentRunReadError(
      "The persisted AI run could not be read.",
      "unavailable",
    );

  let body: unknown;
  try {
    body = await response.json();
  } catch {
    throw new AgentRunReadError(
      "The AI run response was invalid.",
      "unavailable",
    );
  }
  if (!isAgentRunResponse(body, binding.agentRunId))
    throw new AgentRunReadError(
      "The AI run response was invalid.",
      "unavailable",
    );
  return body;
}
