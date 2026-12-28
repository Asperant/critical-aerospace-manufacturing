/**
 * Render projection of a RecoveryPlan (IC-SCH-004, whose candidates carry the
 * IC-SCH-003 content) together with an independent validation report. Nothing
 * here computes an objective, ranks candidates or judges feasibility.
 */
import type {
  Candidate,
  RecoveryPlan,
} from "../contract/recoveryPlan.generated";

export type VerdictStatus = "VALID" | "INCOMPLETE" | "INVALID";

export interface ViolationView {
  scope: string;
  code: string;
  subject: string | null;
}

/**
 * UI-local projection of the independent ScheduleValidator's report, not a wire
 * contract: the BFF must adapt the published
 * scheduler.schedule-validation-evidence.v1 into it.
 */
export interface IndependentReportView {
  status: VerdictStatus;
  validatorId: string;
  validatorVersion: string;
  checkedAt: string | null;
  planId: string | null;
  planContentDigest: string | null;
  worldId: string | null;
  snapshotRevision: string | null;
  planViolations: ViolationView[];
  candidates: {
    candidateId: string;
    status: VerdictStatus;
    violations: ViolationView[];
  }[];
  unverified: string[];
}

/** NOT_BOUND: a report exists but is not provably about this exact plan. */
export type ReportBinding = "ABSENT" | "APPLIED" | "NOT_BOUND";

export interface CandidateReview {
  candidate: Candidate;
  recommended: boolean;
  rank: number | null;
  /** One entry per objective term, in term order; null means not computed. */
  objectiveValues: (number | null)[];
  verdict: VerdictStatus | "NOT_VALIDATED";
  violations: ViolationView[];
}

export interface PlanReview {
  expired: boolean;
  binding: ReportBinding;
  planViolations: ViolationView[];
  unverified: string[];
  candidates: CandidateReview[];
}

function bind(
  plan: RecoveryPlan,
  report: IndependentReportView | null,
): ReportBinding {
  if (report === null) return "ABSENT";
  return report.planId === plan.recovery_plan_id &&
    report.planContentDigest === plan.content_digest &&
    report.worldId === plan.world_id &&
    report.snapshotRevision === plan.source_snapshot.snapshot_revision
    ? "APPLIED"
    : "NOT_BOUND";
}

function judge(
  candidateId: string,
  report: IndependentReportView | null,
): Pick<CandidateReview, "verdict" | "violations"> {
  if (report === null) return { verdict: "NOT_VALIDATED", violations: [] };
  const own = report.candidates.filter((c) => c.candidateId === candidateId);
  // A plan-level violation applies to every candidate in the plan.
  const violations = [
    ...report.planViolations,
    ...own.flatMap((c) => c.violations),
  ];
  // An INVALID report that names no reason anywhere is not read as a pass.
  const unexplained =
    report.status === "INVALID" &&
    report.planViolations.length === 0 &&
    report.candidates.every(
      (c) => c.status !== "INVALID" && c.violations.length === 0,
    );
  if (
    violations.length > 0 ||
    unexplained ||
    own.some((c) => c.status === "INVALID")
  )
    return { verdict: "INVALID", violations };
  // A candidate reported twice or not at all has no single verdict.
  const [only, ...rest] = own;
  if (only === undefined || rest.length > 0)
    return { verdict: "NOT_VALIDATED", violations };
  // The validator reports INCOMPLETE only while something is unverified, so a
  // VALID candidate inside an INCOMPLETE report contradicts itself.
  const complete =
    only.status === "VALID" &&
    report.status !== "INCOMPLETE" &&
    report.unverified.length === 0;
  return { verdict: complete ? "VALID" : "INCOMPLETE", violations };
}

/** Expired from `valid_until` on; an unreadable expiry counts as expired. */
export function isExpired(validUntil: string, atMs: number): boolean {
  return !(atMs < Date.parse(validUntil));
}

export function buildPlanReview(
  plan: RecoveryPlan,
  report: IndependentReportView | null,
  expired: boolean,
): PlanReview {
  const binding = bind(plan, report);
  const applied = binding === "APPLIED" ? report : null;
  const ranking =
    plan.comparison.status === "COMPUTED" ? plan.comparison.ranking : [];
  return {
    expired,
    binding,
    planViolations: applied?.planViolations ?? [],
    unverified: applied?.unverified ?? [],
    candidates: plan.candidate_schedules.map((candidate) => {
      const position = ranking.indexOf(candidate.candidate_id);
      return {
        candidate,
        recommended: candidate.candidate_id === plan.recommended_candidate_id,
        rank: position < 0 ? null : position + 1,
        objectiveValues: plan.objective_profile.terms.map((term) => {
          const found = candidate.predicted_objectives.find(
            (o) => o.metric === term.metric && o.unit === term.unit,
          );
          return found?.status === "COMPUTED" ? found.value : null;
        }),
        ...judge(candidate.candidate_id, applied),
      };
    }),
  };
}
