import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import type { RecoveryPlan } from "../contract/recoveryPlan.generated";
import { useOptionalSession } from "../session/SessionProvider";
import { PlanReviewView } from "./PlanReviewView";
import type { IndependentReportView } from "./planReviewViewModel";
import {
  activateSchedule,
  evidenceToReportView,
  fetchPlanningOverview,
  PlanningClientError,
  requestPlanningApproval,
  type ApprovalRequestResponse,
  type PlanningEvidenceSummary,
} from "./planningClient";
import "./planning.css";

export function PlanningPage({
  plan: propPlan,
  report: propReport = null,
  now,
  worldId = "DEMO-WORLD",
}: {
  plan?: RecoveryPlan | null;
  report?: IndependentReportView | null;
  /** Pins the clock for tests; live expiry follows the wall clock. */
  now?: Date | undefined;
  worldId?: string;
} = {}) {
  const controlled = propPlan !== undefined;
  const session = useOptionalSession();
  const csrfToken =
    session?.status === "authenticated" ? session.session.csrf_token : null;
  const [livePlan, setLivePlan] = useState<RecoveryPlan | null>(null);
  const [liveEvidence, setLiveEvidence] =
    useState<PlanningEvidenceSummary | null>(null);
  const [loading, setLoading] = useState(!controlled);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [approvalId, setApprovalId] = useState("");
  const [activating, setActivating] = useState(false);
  const [activationError, setActivationError] = useState<string | null>(null);
  const [activationResult, setActivationResult] = useState<Record<
    string,
    unknown
  > | null>(null);
  const [requestingApproval, setRequestingApproval] = useState(false);
  const [requestApprovalError, setRequestApprovalError] = useState<
    string | null
  >(null);
  const [createdApproval, setCreatedApproval] =
    useState<ApprovalRequestResponse | null>(null);

  useEffect(() => {
    if (controlled) return;
    const controller = new AbortController();
    let active = true;
    void Promise.resolve()
      .then(() => {
        if (!active) return null;
        setLoading(true);
        setLoadError(null);
        return fetchPlanningOverview(worldId, controller.signal);
      })
      .then((res) => {
        if (!active || !res || controller.signal.aborted) return;
        setLivePlan(res.plan);
        setLiveEvidence(res.evidence);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (!active || controller.signal.aborted) return;
        setLoading(false);
        setLoadError(
          err instanceof Error ? err.message : "Planning data unavailable.",
        );
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [controlled, worldId]);

  const plan = controlled ? propPlan : livePlan;
  const report = controlled ? propReport : evidenceToReportView(liveEvidence);

  async function handleRequestApproval() {
    if (!liveEvidence) return;
    setRequestingApproval(true);
    setRequestApprovalError(null);
    try {
      const created = await requestPlanningApproval(
        liveEvidence.world_id,
        csrfToken,
      );
      setCreatedApproval(created);
      setApprovalId(created.approval_request_id);
    } catch (err: unknown) {
      if (err instanceof PlanningClientError) {
        setRequestApprovalError(`HTTP ${err.status}: ${err.message}`);
      } else {
        setRequestApprovalError(
          err instanceof Error ? err.message : "Approval request failed.",
        );
      }
    } finally {
      setRequestingApproval(false);
    }
  }

  async function handleActivate() {
    if (!liveEvidence || !approvalId.trim()) return;
    setActivating(true);
    setActivationError(null);
    setActivationResult(null);
    try {
      const result = await activateSchedule(
        {
          world_id: liveEvidence.world_id,
          run_id: liveEvidence.run_id,
          branch_id: liveEvidence.branch_id,
          proposal_id: liveEvidence.proposal_id,
          schedule_id: liveEvidence.schedule_id,
          schedule_revision: liveEvidence.schedule_revision,
          validator_evidence_id: liveEvidence.evidence_id,
          validator_evidence_digest: liveEvidence.evidence_digest,
          approval_id: approvalId.trim(),
          policy_revision: "1.2.0",
          expires_at: new Date(Date.now() + 3600_000).toISOString(),
        },
        csrfToken,
      );
      setActivationResult(result);
    } catch (err: unknown) {
      if (err instanceof PlanningClientError) {
        setActivationError(`HTTP ${err.status}: ${err.message}`);
      } else {
        setActivationError(
          err instanceof Error ? err.message : "Schedule activation failed.",
        );
      }
    } finally {
      setActivating(false);
    }
  }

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
      {loading ? (
        <section className="card" aria-label="Recovery plan">
          <p>Loading recovery plan and validation evidence...</p>
        </section>
      ) : loadError ? (
        <section className="card" aria-label="Recovery plan">
          <h2>Planning data unavailable</h2>
          <p role="alert">{loadError}</p>
        </section>
      ) : plan === null ? (
        <section className="card" aria-label="Recovery plan">
          <h2>No recovery plan available</h2>
          <p>
            Plan data is not connected yet. No plan or validation verdict is
            shown.
          </p>
        </section>
      ) : (
        <>
          <PlanReviewView plan={plan} report={report} now={now} />
          {liveEvidence ? (
            <section
              className="card"
              aria-label="Validation evidence and activation"
            >
              <h2>Durable validation evidence &amp; activation gate</h2>
              <dl className="plan-facts">
                <div>
                  <dt>Evidence ID</dt>
                  <dd>{liveEvidence.evidence_id}</dd>
                </div>
                <div>
                  <dt>Evidence digest</dt>
                  <dd>{liveEvidence.evidence_digest}</dd>
                </div>
                <div>
                  <dt>Source revision ID</dt>
                  <dd>
                    {liveEvidence.source_revision_id ??
                      liveEvidence.source_binding?.source_revision_id ??
                      liveEvidence.source_revision ??
                      "—"}
                  </dd>
                </div>
                <div>
                  <dt>Source digest</dt>
                  <dd>{liveEvidence.source_digest}</dd>
                </div>
                <div>
                  <dt>Run / Branch</dt>
                  <dd>
                    {liveEvidence.run_id} / {liveEvidence.branch_id}
                  </dd>
                </div>
                <div>
                  <dt>Proposal / Schedule</dt>
                  <dd>
                    {liveEvidence.proposal_id} · {liveEvidence.schedule_id}@
                    {liveEvidence.schedule_revision}
                  </dd>
                </div>
              </dl>
              <p>
                Request human approval for this validated plan, then review or
                record a decision from a separate approver in{" "}
                <Link to="/approvals">APPROVALS</Link> before requesting Core
                schedule activation.
              </p>
              <div>
                <button
                  type="button"
                  disabled={
                    requestingApproval || liveEvidence.status !== "VALID"
                  }
                  onClick={() => void handleRequestApproval()}
                >
                  {requestingApproval
                    ? "Requesting approval..."
                    : "Request HITL approval"}
                </button>
              </div>
              {requestApprovalError ? (
                <p role="alert">{requestApprovalError}</p>
              ) : null}
              {createdApproval ? (
                <p role="status">
                  Approval request {createdApproval.approval_request_id} (
                  {createdApproval.status}) —{" "}
                  <Link
                    to={`/approvals?approval_request_id=${encodeURIComponent(createdApproval.approval_request_id)}`}
                  >
                    Open in Approval Center
                  </Link>
                  . A different MANUFACTURING_OPERATIONS operator must approve
                  before activation.
                </p>
              ) : null}
              <div>
                <label>
                  Approval request ID{" "}
                  <input
                    type="text"
                    value={approvalId}
                    onChange={(e) => setApprovalId(e.target.value)}
                    placeholder="APR-..."
                  />
                </label>{" "}
                <button
                  type="button"
                  disabled={activating || !approvalId.trim()}
                  onClick={() => void handleActivate()}
                >
                  {activating ? "Activating..." : "Activate schedule"}
                </button>
              </div>
              {activationError ? <p role="alert">{activationError}</p> : null}
              {activationResult ? (
                <p role="status">
                  Schedule activation accepted:{" "}
                  {JSON.stringify(activationResult)} — inspect Twin state in{" "}
                  <Link to="/">OPERATOR VIEW</Link>.
                </p>
              ) : null}
            </section>
          ) : null}
        </>
      )}
    </div>
  );
}
