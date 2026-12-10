import type { RecoveryPlan } from "../contract/recoveryPlan.generated";
import { PlanReviewView } from "./PlanReviewView";
import type { IndependentReportView } from "./planReviewViewModel";
import "./planning.css";

/**
 * The operations BFF publishes no plan or validation query yet, so the route
 * renders without data and says so.
 */
export function PlanningPage({
  plan = null,
  report = null,
  now,
}: {
  plan?: RecoveryPlan | null;
  report?: IndependentReportView | null;
  /** Pins the clock for tests; live expiry follows the wall clock. */
  now?: Date | undefined;
} = {}) {
  return (
    <div className="page-stack planning-page">
      <header className="page-heading">
        <div>
          <p className="eyebrow">Recovery planning</p>
          <h1>Planning and validation</h1>
          <p className="page-description">
            Compare candidate plans, their rationale and their validation status
            before anything is approved.
          </p>
        </div>
      </header>
      {plan === null ? (
        <section className="card" aria-label="Recovery plan">
          <h2>No recovery plan available</h2>
          <p>
            Plan data is not connected yet. No plan or validation verdict is
            shown.
          </p>
        </section>
      ) : (
        <PlanReviewView plan={plan} report={report} now={now} />
      )}
    </div>
  );
}
