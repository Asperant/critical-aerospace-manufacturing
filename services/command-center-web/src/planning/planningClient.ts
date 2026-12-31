import type { RecoveryPlan } from "../contract/recoveryPlan.generated";
import type {
  IndependentReportView,
  VerdictStatus,
} from "./planReviewViewModel";

export interface PlanningEvidenceSummary {
  evidence_id: string;
  evidence_digest: string;
  world_id: string;
  run_id: string;
  branch_id: string;
  proposal_id: string;
  schedule_id: string;
  schedule_revision: string;
  source_revision_id?: string;
  source_revision?: string;
  source_digest: string;
  status: string;
  checked_at?: string;
  validator_id?: string;
  validator_version?: string;
  plan_violations?: Array<{
    scope: string;
    code: string;
    subject: string | null;
  }>;
  unverified?: string[];
  candidate_reports?: Array<{
    candidate_id: string;
    status: string;
    violations?: Array<{ scope: string; code: string; subject: string | null }>;
  }>;
  source_binding?: {
    plan_id?: string;
    plan_content_digest?: string;
    snapshot_revision?: string;
    source_revision_id?: string;
    candidate_id?: string;
  };
}

export interface PlanningOverviewResponse {
  world_id: string;
  run_id: string;
  branch_id: string;
  plan: RecoveryPlan | null;
  evidence: PlanningEvidenceSummary | null;
  errors?: string[];
}

export interface ActivateSchedulePayload {
  world_id: string;
  run_id: string;
  branch_id: string;
  proposal_id: string;
  schedule_id: string;
  schedule_revision: string;
  validator_evidence_id: string;
  validator_evidence_digest: string;
  approval_id: string;
  policy_revision: string;
  expires_at: string;
}

export class PlanningClientError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function evidenceToReportView(
  evidence: PlanningEvidenceSummary | null,
): IndependentReportView | null {
  if (!evidence) return null;
  const verdict: VerdictStatus =
    evidence.status === "VALID" || evidence.status === "INCOMPLETE"
      ? evidence.status
      : "INVALID";
  const binding = evidence.source_binding;
  return {
    status: verdict,
    validatorId: evidence.validator_id ?? "schedule-validator",
    validatorVersion: evidence.validator_version ?? "1",
    checkedAt: evidence.checked_at ?? null,
    planId: binding?.plan_id ?? null,
    planContentDigest: binding?.plan_content_digest ?? null,
    worldId: evidence.world_id,
    snapshotRevision: binding?.snapshot_revision ?? evidence.source_digest,
    planViolations: evidence.plan_violations ?? [],
    candidates: (evidence.candidate_reports ?? []).map((c) => ({
      candidateId: c.candidate_id,
      status:
        c.status === "VALID" || c.status === "INCOMPLETE"
          ? c.status
          : "INVALID",
      violations: c.violations ?? [],
    })),
    unverified: evidence.unverified ?? [],
  };
}

export async function fetchPlanningOverview(
  worldId: string,
  signal?: AbortSignal,
): Promise<PlanningOverviewResponse> {
  const response = await fetch(
    `/v1/planning/overview?world_id=${encodeURIComponent(worldId)}`,
    {
      credentials: "same-origin",
      ...(signal !== undefined ? { signal } : {}),
    },
  );
  if (!response.ok) {
    let detail = `Planning overview failed (${response.status})`;
    try {
      const body = (await response.json()) as {
        message?: string;
        detail?: string;
      };
      detail = body.message ?? body.detail ?? detail;
    } catch {
      // keep default message
    }
    throw new PlanningClientError(response.status, detail);
  }
  return (await response.json()) as PlanningOverviewResponse;
}

export interface ApprovalRequestResponse {
  approval_request_id: string;
  status: string;
  requester_id: string;
  binding_sha256: string;
  created_at: string;
  expires_at: string;
}

export async function requestPlanningApproval(
  worldId: string,
  csrfToken: string | null,
  signal?: AbortSignal,
): Promise<ApprovalRequestResponse> {
  const response = await fetch("/v1/planning/approval-requests", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
    },
    body: JSON.stringify({ world_id: worldId }),
    ...(signal !== undefined ? { signal } : {}),
  });
  const body = (await response.json().catch(() => ({}))) as Record<
    string,
    unknown
  >;
  if (!response.ok) {
    const msg =
      (typeof body.message === "string" && body.message) ||
      (typeof body.detail === "string" && body.detail) ||
      `Approval request failed (${response.status})`;
    throw new PlanningClientError(response.status, msg);
  }
  return body as unknown as ApprovalRequestResponse;
}

export async function activateSchedule(
  payload: ActivateSchedulePayload,
  csrfToken: string | null,
  signal?: AbortSignal,
): Promise<Record<string, unknown>> {
  const response = await fetch("/v1/planning/schedules/activate", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
    },
    body: JSON.stringify(payload),
    ...(signal !== undefined ? { signal } : {}),
  });
  const body = (await response.json().catch(() => ({}))) as Record<
    string,
    unknown
  >;
  if (!response.ok) {
    const msg =
      (typeof body.message === "string" && body.message) ||
      (typeof body.detail === "string" && body.detail) ||
      `Schedule activation failed (${response.status})`;
    throw new PlanningClientError(response.status, msg);
  }
  return body;
}
