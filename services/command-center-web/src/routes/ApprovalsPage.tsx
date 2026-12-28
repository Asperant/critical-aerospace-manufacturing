import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { useSession, useSessionActions } from "../session/SessionProvider";
import {
  ApprovalClientError,
  decideApproval,
  getApproval,
  listApprovals,
  type ApprovalDetail,
  type ApprovalSummary,
} from "../approvals/approvalsClient";

export function ApprovalsPage() {
  const [searchParams] = useSearchParams();
  const requestedApprovalId = searchParams.get("approval_request_id")?.trim();
  const session = useSession();
  const { expire } = useSessionActions();
  const [filter, setFilter] = useState<"PENDING" | "COMPLETED">("PENDING");
  const [items, setItems] = useState<ApprovalSummary[]>([]);
  const [detail, setDetail] = useState<ApprovalDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const detailRequestId = useRef(0);
  const actorId =
    session.status === "authenticated" ? session.session.actor.actor_id : null;
  const selfApproval = detail !== null && actorId === detail.item.requester_id;
  const [status, setStatus] = useState<"loading" | "ready" | "error">(
    "loading",
  );
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [decisionReason, setDecisionReason] = useState("");
  const [receipt, setReceipt] = useState<string | null>(null);
  const [reloads, setReloads] = useState(0);

  const load = useCallback(() => setReloads((value) => value + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    const loadData = async () => {
      detailRequestId.current += 1;
      setDetail(null);
      setDetailLoading(false);
      setStatus("loading");
      setError(null);
      if (!requestedApprovalId) setDetail(null);
      try {
        const page = await listApprovals(filter, controller.signal);
        if (controller.signal.aborted) return;
        setItems(page.items);
        setStatus("ready");
      } catch (caught) {
        if (controller.signal.aborted) return;
        if (caught instanceof ApprovalClientError && caught.status === 401)
          expire();
        setItems([]);
        setStatus("error");
        setError(
          caught instanceof Error
            ? caught.message
            : "Approval records are unavailable.",
        );
      }
    };
    void loadData();
    return () => controller.abort();
  }, [filter, reloads, expire, requestedApprovalId]);

  useEffect(() => {
    if (!requestedApprovalId) return;
    const controller = new AbortController();
    void getApproval(requestedApprovalId, controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        setDetail(value);
        setError(null);
      })
      .catch((caught: unknown) => {
        if (controller.signal.aborted) return;
        if (caught instanceof ApprovalClientError && caught.status === 401)
          expire();
        setDetail(null);
        setError(
          caught instanceof Error
            ? caught.message
            : "Approval detail is unavailable.",
        );
      });
    return () => controller.abort();
  }, [requestedApprovalId, expire]);

  async function open(item: ApprovalSummary) {
    const requestId = detailRequestId.current + 1;
    detailRequestId.current = requestId;
    setError(null);
    setReceipt(null);
    setDetail(null);
    setDetailLoading(true);
    try {
      const result = await getApproval(
        item.approval_request_id,
        new AbortController().signal,
      );
      if (detailRequestId.current === requestId) {
        setDetail(result);
      }
    } catch (caught) {
      if (detailRequestId.current === requestId) {
        setError(
          caught instanceof Error
            ? caught.message
            : "Approval detail is unavailable.",
        );
      }
    } finally {
      if (detailRequestId.current === requestId) {
        setDetailLoading(false);
      }
    }
  }

  async function submit(decision: "APPROVE" | "REJECT") {
    if (session.status !== "authenticated" || !detail) return;
    if (
      detail.item.status !== "PENDING" ||
      Date.parse(detail.item.expires_at) <= Date.now()
    ) {
      setError(
        "This approval is expired or no longer pending. Reload before deciding.",
      );
      return;
    }
    const reason = decisionReason.trim();
    if (!reason) {
      setError("Enter a reason for this decision.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await decideApproval(
        detail.item.approval_request_id,
        {
          decision,
          request_revision: detail.item.request_revision,
          binding_sha256: detail.item.binding_sha256,
          expected_revision: detail.item.binding.expected_revision,
          policy_version: detail.item.binding.authority.policy_version,
          idempotency_key: crypto.randomUUID(),
          reason,
        },
        session.session.csrf_token,
        new AbortController().signal,
      );
      setReceipt(String(result.outcome ?? "Decision recorded"));
      setReloads((value) => value + 1);
    } catch (caught) {
      if (caught instanceof ApprovalClientError && caught.status === 401)
        expire();
      setError(
        caught instanceof Error
          ? caught.message
          : "The approval decision was refused.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="overview-page" aria-labelledby="approvals-heading">
      <div className="page-heading">
        <div>
          <p className="eyebrow">Human authority</p>
          <h1 id="approvals-heading">Approval Center</h1>
          <p className="page-subtitle">
            Inspect exact proposal and plan bindings, risk, policy, expiry,
            presentation and decision history.
          </p>
        </div>
      </div>
      <p>
        <Link to="/overview">Back to overview</Link>
      </p>
      <div role="group" aria-label="Approval status filter">
        <button
          type="button"
          aria-pressed={filter === "PENDING"}
          onClick={() => setFilter("PENDING")}
        >
          Pending
        </button>{" "}
        <button
          type="button"
          aria-pressed={filter === "COMPLETED"}
          onClick={() => setFilter("COMPLETED")}
        >
          Completed
        </button>
      </div>
      {receipt ? (
        <p role="status">
          Approval record response: {receipt}. This receipt does not mean the
          protected action was executed.
        </p>
      ) : null}
      {error ? <p role="alert">{error}</p> : null}
      {status === "loading" ? <p role="status">Loading approvals…</p> : null}
      {detailLoading ? <p role="status">Loading selected approval…</p> : null}
      {status === "error" ? (
        <button type="button" onClick={load}>
          Retry approvals
        </button>
      ) : null}
      {status === "ready" && items.length === 0 ? (
        <p>No approvals in this view.</p>
      ) : null}
      <ul aria-label="Approval requests">
        {items.map((item) => (
          <li key={item.approval_request_id}>
            <button type="button" onClick={() => void open(item)}>
              {item.binding.authority.action_id} · {item.status} ·{" "}
              {item.approval_request_id}
            </button>
            <p>
              Proposal {item.binding.action_proposal_id} revision{" "}
              {item.binding.proposal_revision}
            </p>
            <p>
              Plan {item.binding.recovery_plan_id ?? "Not bound"}
              {item.binding.recovery_plan_content_digest
                ? ` · digest ${item.binding.recovery_plan_content_digest}`
                : ""}
              ; candidate {item.binding.schedule_candidate_id ?? "Not bound"}
            </p>
            <p>
              Target {item.binding.target} revision{" "}
              {item.binding.target_revision} · world {item.binding.world_id} ·
              expected revision {item.binding.expected_revision}
            </p>
            <p>
              Risk {item.binding.authority.risk_class} · policy{" "}
              {item.binding.authority.policy_id} v
              {item.binding.authority.policy_version} · expires{" "}
              {item.expires_at}
            </p>
            <p>
              Requester {item.requester_id} · quorum{" "}
              {item.binding.authority.required_approval_count} (
              {item.binding.authority.required_approver_roles.join(", ")})
            </p>
          </li>
        ))}
      </ul>
      {detail ? (
        <section aria-labelledby="approval-detail-heading">
          <h2 id="approval-detail-heading">
            Approval detail: {detail.item.approval_request_id}
          </h2>
          <p>
            Bound decision context{" "}
            {detail.item.binding.decision_context_version}; action{" "}
            {detail.item.binding.authority.action_id} v
            {detail.item.binding.authority.action_version}, policy{" "}
            {detail.item.binding.authority.policy_id} v
            {detail.item.binding.authority.policy_version}, reason{" "}
            {detail.item.binding.authority.reason_code}.
          </p>
          <h3>{detail.presentation.summary}</h3>
          <p>{detail.presentation.reason}</p>
          <p>Risk: {detail.presentation.risk_summary}</p>
          <p>Reversibility: {detail.presentation.reversibility}</p>
          {detail.presentation.unknowns.length ? (
            <p>Unknowns: {detail.presentation.unknowns.join("; ")}</p>
          ) : null}
          {detail.presentation.evidence_refs.length ? (
            <p>Evidence: {detail.presentation.evidence_refs.join(", ")}</p>
          ) : null}
          <h3>Audit history</h3>
          <ol>
            {detail.audit_records.map((record) => (
              <li key={record.record_id}>
                {record.decision} · {record.actor_type} {record.actor_id} (
                {record.role}) · {record.recorded_at} · binding{" "}
                {record.binding_sha256}
                {record.reason ? ` · reason: ${record.reason}` : ""}
              </li>
            ))}
          </ol>
          {detail.item.status === "PENDING" ? (
            <div>
              <label>
                Decision reason{" "}
                <textarea
                  value={decisionReason}
                  onChange={(event) => setDecisionReason(event.target.value)}
                />
              </label>
              <button
                type="button"
                disabled={busy || selfApproval}
                onClick={() => void submit("APPROVE")}
              >
                Approve bound proposal
              </button>{" "}
              <button
                type="button"
                disabled={busy || selfApproval}
                onClick={() => void submit("REJECT")}
              >
                Reject with reason
              </button>
              {selfApproval ? (
                <p role="alert">
                  The requester cannot approve or reject their own request.
                </p>
              ) : null}
              <p>
                Decision records human intent only. The backend rechecks
                identity, exact binding, freshness, expiry, policy and quorum.
                Protected actions require their own governed execution.
              </p>
            </div>
          ) : (
            <p>
              This approval is {detail.item.status}; decisions are disabled.
            </p>
          )}
        </section>
      ) : null}
    </section>
  );
}
