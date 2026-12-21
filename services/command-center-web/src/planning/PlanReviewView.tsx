import type { ReactNode } from "react";

import type { RecoveryPlan } from "../contract/recoveryPlan.generated";
import {
  buildPlanReview,
  type CandidateReview,
  type IndependentReportView,
  type PlanReview,
  type ViolationView,
} from "./planReviewViewModel";
import { useExpired } from "./useExpired";

const VERDICTS: Record<CandidateReview["verdict"], [string, string]> = {
  VALID: ["VALID", "status-good"],
  INCOMPLETE: ["INCOMPLETE — not proven feasible", "status-warning"],
  INVALID: ["INVALID", "status-critical"],
  NOT_VALIDATED: ["NOT VALIDATED", "status-neutral"],
};

// A producer's claim is never coloured as a verdict.
const PRODUCER_REPORTS = {
  NOT_RUN: "Not run",
  REPORTED_VALID: "Producer claims valid (unattested)",
  REPORTED_INVALID: "Producer claims invalid (unattested)",
};

const SOLVE_FAILURES = ["INFEASIBLE", "TIMEOUT", "ERROR"];

function Verdict({
  verdict,
  expired,
}: {
  verdict: CandidateReview["verdict"];
  expired: boolean;
}) {
  const [label, tone] =
    expired && verdict === "VALID"
      ? ["VALID when checked — plan expired", "status-neutral"]
      : VERDICTS[verdict];
  return <span className={`status-badge ${tone}`}>{label}</span>;
}

function Violations({ items }: { items: ViolationView[] }) {
  return (
    <ul className="plan-list">
      {items.map((v, index) => (
        <li key={index}>
          <code>
            {v.scope} / {v.code}
          </code>
          {v.subject === null ? null : <> on {v.subject}</>}
        </li>
      ))}
    </ul>
  );
}

function ValidationSummary({
  review,
  report,
}: {
  review: PlanReview;
  report: IndependentReportView | null;
}) {
  return (
    <section
      className="card plan-validation"
      aria-labelledby="plan-validation-heading"
    >
      <h2 id="plan-validation-heading">Independent validation</h2>
      {review.binding === "APPLIED" && report !== null ? (
        <>
          <p>
            Checked by {report.validatorId} {report.validatorVersion} at{" "}
            {report.checkedAt ?? "an unrecorded time"}.
          </p>
          <ul className="plan-verdicts">
            {review.candidates.map(({ candidate, verdict }) => (
              <li key={candidate.candidate_id}>
                <code>{candidate.candidate_id}</code>{" "}
                <Verdict verdict={verdict} expired={review.expired} />
              </li>
            ))}
          </ul>
          {review.planViolations.length > 0 ? (
            <>
              <h3>Violations affecting the whole plan</h3>
              <Violations items={review.planViolations} />
            </>
          ) : null}
          {review.unverified.length > 0 ? (
            <>
              <h3>Not verified by the validator</h3>
              <ul className="plan-list plan-unverified">
                {review.unverified.map((name) => (
                  <li key={name}>
                    <code>{name}</code>
                  </li>
                ))}
              </ul>
            </>
          ) : null}
        </>
      ) : (
        <p role="alert">
          {review.binding === "NOT_BOUND"
            ? "A validation report was supplied but does not match this exact plan, so it is not applied. No candidate is validated."
            : "No independent validation report is available. No candidate is validated."}
        </p>
      )}
      <p className="plan-note">
        A producer&apos;s own report is not validation. This view grants no
        approval or execution.
      </p>
    </section>
  );
}

function Comparison({
  plan,
  review,
}: {
  plan: RecoveryPlan;
  review: PlanReview;
}) {
  const row = (label: string, cell: (c: CandidateReview) => ReactNode) => (
    <tr key={label}>
      <th scope="row">{label}</th>
      {review.candidates.map((c) => (
        <td key={c.candidate.candidate_id}>{cell(c)}</td>
      ))}
    </tr>
  );
  return (
    <section className="card" aria-labelledby="plan-comparison-heading">
      <h2 id="plan-comparison-heading">Plan comparison</h2>
      <div
        className="plan-table-scroll"
        role="region"
        aria-label="Candidate comparison table"
        tabIndex={0}
      >
        <table className="plan-table">
          <thead>
            <tr>
              <th scope="col">Measure</th>
              {review.candidates.map(({ candidate, recommended }) => (
                <th scope="col" key={candidate.candidate_id}>
                  <code>{candidate.candidate_id}</code>
                  {recommended ? (
                    <span className="plan-recommended">
                      Producer recommended
                    </span>
                  ) : null}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {row("Independent verdict", (c) => (
              <Verdict verdict={c.verdict} expired={review.expired} />
            ))}
            {row(
              "Producer report",
              (c) => PRODUCER_REPORTS[c.candidate.validation_result.status],
            )}
            {row("Solve status", ({ candidate }) => (
              <span
                className={`status-badge ${
                  SOLVE_FAILURES.includes(candidate.solve.status)
                    ? "status-critical"
                    : "status-neutral"
                }`}
              >
                {candidate.solve.status}
              </span>
            ))}
            {row("Producer ranking", (c) => c.rank ?? "Not ranked")}
            {plan.objective_profile.terms.map((term, index) =>
              row(
                `${term.metric} (${term.unit}, ${term.direction.toLowerCase()}, weight ${term.weight})`,
                (c) => c.objectiveValues[index] ?? "Not computed",
              ),
            )}
            {row("Moved assignments", ({ candidate }) =>
              candidate.stability.status === "COMPUTED"
                ? candidate.stability.moved_assignment_count
                : "Not computed",
            )}
            {row("Counterfactual", ({ candidate }) =>
              candidate.counterfactual.status === "AVAILABLE" ? (
                <>
                  <code>{candidate.counterfactual.result_ref}</code> in world{" "}
                  <code>
                    {candidate.counterfactual.counterfactual_world_id}
                  </code>
                </>
              ) : (
                "Not run"
              ),
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function CandidateDetail({ item }: { item: CandidateReview }) {
  const { candidate, violations } = item;
  return (
    <details className="card plan-candidate">
      <summary>
        <code>{candidate.candidate_id}</code> — {candidate.assignments.length}{" "}
        planned assignments
      </summary>
      <p>
        {candidate.algorithm.algorithm_id}{" "}
        {candidate.algorithm.algorithm_version}; horizon{" "}
        {candidate.horizon.start_at} to {candidate.horizon.end_at}.
      </p>
      {violations.length > 0 ? <Violations items={violations} /> : null}
      {candidate.assignments.length === 0 ? (
        <p>This candidate has no assignments.</p>
      ) : (
        <div
          className="plan-table-scroll"
          role="region"
          aria-label={`Assignments of ${candidate.candidate_id}`}
          tabIndex={0}
        >
          <table className="plan-table">
            <thead>
              <tr>
                {["Lot", "Visit", "Equipment", "Start", "End", "Batch"].map(
                  (name) => (
                    <th scope="col" key={name}>
                      {name}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {candidate.assignments.map((a) => (
                <tr key={a.assignment_id}>
                  <th scope="row">{a.lot_id}</th>
                  <td>{a.visit_id}</td>
                  <td>{a.equipment_id}</td>
                  <td>{a.start_at}</td>
                  <td>{a.end_at}</td>
                  <td>{a.batch_id ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </details>
  );
}

function Context({ plan }: { plan: RecoveryPlan }) {
  return (
    <section className="card" aria-labelledby="plan-context-heading">
      <h2 id="plan-context-heading">Objectives and rationale</h2>
      <p>
        Objective profile {plan.objective_profile.profile_id}{" "}
        {plan.objective_profile.profile_version} (
        {plan.objective_profile.method}).
      </p>
      {plan.rationale.status === "TRACE_DERIVED" ? (
        <>
          <p>{plan.rationale.summary}</p>
          <p>Trace references: {plan.rationale.trace_refs.join(", ")}</p>
        </>
      ) : (
        <p>No rationale is available.</p>
      )}
      <h3>Assumptions</h3>
      <ul className="plan-list">
        {plan.assumptions.map((a) => (
          <li key={a.assumption_id}>{a.statement}</li>
        ))}
      </ul>
      <h3>Affected material and equipment</h3>
      <ul className="plan-list">
        {plan.affected_material.map((m) => (
          <li key={`${m.lot_id}/${m.visit_id}`}>
            {m.lot_id} at {m.visit_id} (route {m.route_id})
          </li>
        ))}
        {plan.affected_equipment.map((e) => (
          <li key={e.equipment_id}>{e.equipment_id}</li>
        ))}
      </ul>
    </section>
  );
}

export function PlanReviewView({
  plan,
  report,
  now,
}: {
  plan: RecoveryPlan;
  report: IndependentReportView | null;
  now?: Date | undefined;
}) {
  const expired = useExpired(plan.valid_until, now);
  const review = buildPlanReview(plan, report, expired);
  const facts: [string, string][] = [
    ["Plan", plan.recovery_plan_id],
    ["Incident", plan.incident_id],
    ["World", plan.world_id],
    ["Snapshot revision", plan.source_snapshot.snapshot_revision],
    ["Base schedule", plan.base_schedule_version ?? "None"],
    ["Generated", plan.generated_at],
    ["Valid until", plan.valid_until],
    [
      "Generator",
      `${plan.generation.generator_id} ${plan.generation.generator_version}`,
    ],
    ["Content digest", plan.content_digest],
  ];
  return (
    <div className="plan-review">
      {plan.generation.kind === "DEVELOPMENT_FIXTURE" ? (
        <p className="plan-banner">
          Development fixture — not operational output.
        </p>
      ) : null}
      {review.expired ? (
        <p className="plan-banner plan-banner-critical" role="alert">
          This plan has expired. Any verdict shown is no longer current.
        </p>
      ) : null}
      <ValidationSummary review={review} report={report} />
      <section className="card" aria-label="Plan identity">
        <dl className="plan-facts">
          {facts.map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </section>
      <Comparison plan={plan} review={review} />
      {review.candidates.map((item) => (
        <CandidateDetail key={item.candidate.candidate_id} item={item} />
      ))}
      <Context plan={plan} />
    </div>
  );
}
