import type {
  ApprovalCenterDetailResponse,
  ApprovalCenterQueryResponse,
  ApprovalDecisionRecordReceipt,
  Summary as GeneratedApprovalSummary,
} from "../contract/generated";
import { fetchWithDeadline } from "../http/fetchWithDeadline";

export type ApprovalSummary = GeneratedApprovalSummary;
export type ApprovalDetail = ApprovalCenterDetailResponse;
export type ApprovalPage = ApprovalCenterQueryResponse;

const APPROVALS_URL = "/v1/approvals";

export class ApprovalClientError extends Error {
  constructor(
    message: string,
    readonly status?: number,
  ) {
    super(message);
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function hasApprovalSummary(value: unknown): value is ApprovalSummary {
  if (!isRecord(value) || !isRecord(value.binding)) return false;
  const binding = value.binding;
  const authority = binding.authority;
  return (
    isRecord(authority) &&
    typeof value.approval_request_id === "string" &&
    typeof value.revision === "string" &&
    ["PENDING", "APPROVED", "REJECTED", "EXPIRED", "SUPERSEDED"].includes(
      String(value.status),
    ) &&
    typeof value.requester_actor_id === "string" &&
    typeof value.created_at === "string" &&
    typeof value.expires_at === "string" &&
    ["CURRENT", "STALE", "EXPIRED", "UNKNOWN"].includes(
      String(value.freshness),
    ) &&
    typeof binding.action_proposal_id === "string" &&
    typeof binding.proposal_revision === "string" &&
    typeof binding.target === "string" &&
    typeof binding.world_id === "string" &&
    typeof binding.base_revision === "string" &&
    typeof binding.decision_context_version === "string" &&
    typeof authority.risk_class === "string" &&
    typeof authority.policy_version === "string"
  );
}

async function request<T>(
  url: string,
  signal: AbortSignal,
  init?: RequestInit,
  fetchImpl: typeof fetch = fetch,
): Promise<T> {
  let response: Response;
  try {
    response = await fetchWithDeadline(
      url,
      {
        credentials: "include",
        cache: "no-store",
        headers: { Accept: "application/json", ...init?.headers },
        signal,
        ...init,
      },
      fetchImpl,
    );
  } catch (error) {
    if (signal.aborted) throw error;
    throw new ApprovalClientError("The approval service could not be reached");
  }
  if (response.status === 401)
    throw new ApprovalClientError("Your session has expired", 401);
  if (!response.ok)
    throw new ApprovalClientError(
      `Approval request failed (${response.status})`,
      response.status,
    );
  try {
    return (await response.json()) as T;
  } catch {
    throw new ApprovalClientError(
      "The approval service returned invalid JSON",
      response.status,
    );
  }
}

export async function listApprovals(
  status: "PENDING" | "COMPLETED",
  signal: AbortSignal,
): Promise<ApprovalPage> {
  const query = new URLSearchParams({ status, limit: "50" });
  const value: unknown = await request(`${APPROVALS_URL}?${query}`, signal);
  if (
    !isRecord(value) ||
    value.contract_version !== "bff.approvals-query.v1" ||
    !Array.isArray(value.items) ||
    !value.items.every(hasApprovalSummary)
  ) {
    throw new ApprovalClientError(
      "Approval records are missing canonical binding context",
    );
  }
  if (
    value.status_filter !== status ||
    !isRecord(value.page) ||
    typeof value.page.limit !== "number" ||
    !(
      value.page.next_cursor === null ||
      typeof value.page.next_cursor === "string"
    )
  ) {
    throw new ApprovalClientError(
      "Approval page metadata does not match the query",
    );
  }
  return value as unknown as ApprovalPage;
}

export async function getApproval(
  id: string,
  signal: AbortSignal,
): Promise<ApprovalDetail> {
  const value: unknown = await request(
    `${APPROVALS_URL}/${encodeURIComponent(id)}`,
    signal,
  );
  if (
    !isRecord(value) ||
    value.contract_version !== "bff.approval-detail.v1" ||
    !hasApprovalSummary(value.item) ||
    !Array.isArray(value.audit_records) ||
    typeof value.consequence_summary !== "string"
  ) {
    throw new ApprovalClientError(
      "Approval detail lacks exact binding or audit context",
    );
  }
  if (
    !value.audit_records.every(
      (item) =>
        isRecord(item) &&
        typeof item.record_id === "string" &&
        typeof item.binding_sha256 === "string",
    )
  ) {
    throw new ApprovalClientError("Approval audit records are invalid");
  }
  return value as unknown as ApprovalDetail;
}

export async function decideApproval(
  id: string,
  input: {
    decision: "APPROVE" | "REJECT";
    expected_revision: string;
    policy_version: string;
    idempotency_key: string;
    rejection_reason: string | null;
  },
  csrfToken: string,
  signal: AbortSignal,
): Promise<ApprovalDecisionRecordReceipt> {
  const value: unknown = await request(
    `${APPROVALS_URL}/${encodeURIComponent(id)}/decision`,
    signal,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify({
        contract_version: "bff.approval-decision.v1",
        ...input,
      }),
    },
  );
  if (
    !isRecord(value) ||
    value.contract_version !== "bff.approval-decision-receipt.v1" ||
    value.approval_request_id !== id ||
    ![
      "RECORDED",
      "REJECTED",
      "STALE",
      "EXPIRED",
      "FORBIDDEN",
      "CONFLICT",
    ].includes(String(value.outcome)) ||
    typeof value.policy_version !== "string" ||
    !isRecord(value.acted_as) ||
    value.acted_as.derived_from !== "SESSION" ||
    typeof value.acted_as.actor_id !== "string"
  ) {
    throw new ApprovalClientError(
      "Approval authority returned an invalid decision receipt",
    );
  }
  return value as unknown as ApprovalDecisionRecordReceipt;
}
