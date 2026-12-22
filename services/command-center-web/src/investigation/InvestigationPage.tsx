import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { useSessionActions } from "../session/SessionProvider";
import { AgentRunReadError, readAiAgentRun } from "./agentRunClient";
import { RootCauseAssessmentView } from "./RootCauseAssessmentView";
import {
  fetchIncidentTimeline,
  IncidentTimelineError,
  type IncidentTimeline,
} from "./timelineClient";
import {
  toInvestigationAssessmentView,
  type InvestigationAssessmentView,
} from "./investigationViewModel";
import "./investigation.css";

type LoadState = "idle" | "loading" | "ready" | "unavailable";

interface LoadedAssessment {
  key: string;
  assessment: InvestigationAssessmentView | null;
  message: string;
}

export function InvestigationPage({
  assessment: suppliedAssessment,
  onOpenEvidence,
}: {
  assessment?: InvestigationAssessmentView | null;
  onOpenEvidence?: ((evidenceRef: string) => void) | undefined;
} = {}) {
  const [queryParams, setQueryParams] = useSearchParams();
  const { expire } = useSessionActions();
  const [loaded, setLoaded] = useState<LoadedAssessment | null>(null);
  const requestedIncidentId =
    queryParams.get("incident_id")?.trim() || undefined;
  const binding = useMemo(() => {
    const agentRunId = queryParams.get("agent_run_id")?.trim() ?? "";
    const runId = queryParams.get("run_id")?.trim() ?? "";
    const branchId = queryParams.get("branch_id")?.trim() ?? "";
    return agentRunId && runId && branchId
      ? { agentRunId, runId, branchId }
      : null;
  }, [queryParams]);
  const bindingKey = binding
    ? JSON.stringify([
        binding.agentRunId,
        binding.runId,
        binding.branchId,
        requestedIncidentId,
      ])
    : null;
  const currentResult = loaded?.key === bindingKey ? loaded : null;
  const assessment =
    suppliedAssessment !== undefined
      ? suppliedAssessment
      : (currentResult?.assessment ?? null);
  const state: LoadState =
    suppliedAssessment !== undefined
      ? suppliedAssessment
        ? "ready"
        : "unavailable"
      : !binding
        ? "idle"
        : currentResult
          ? currentResult.assessment
            ? "ready"
            : "unavailable"
          : "loading";
  const incidentId = assessment?.incidentId ?? requestedIncidentId;
  const message =
    suppliedAssessment !== undefined ? null : currentResult?.message;

  useEffect(() => {
    if (!binding || bindingKey === null || suppliedAssessment !== undefined)
      return;
    const controller = new AbortController();
    void readAiAgentRun(binding, controller.signal).then(
      (run) => {
        if (controller.signal.aborted) return;
        const view =
          run.state === "COMPLETED"
            ? toInvestigationAssessmentView(
                run.output,
                binding,
                requestedIncidentId,
              )
            : null;
        setLoaded({
          key: bindingKey,
          assessment: view,
          message: view
            ? ""
            : run.state === "COMPLETED"
              ? "This persisted run has no typed RootCauseAssessment. Generic AI output is not displayed as an RCA."
              : "This persisted AgentRun did not complete successfully; its output is unavailable as an RCA.",
        });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        if (
          error instanceof AgentRunReadError &&
          error.kind === "unauthenticated"
        )
          expire();
        setLoaded({
          key: bindingKey,
          assessment: null,
          message:
            error instanceof Error
              ? error.message
              : "The persisted assessment is unavailable.",
        });
      },
    );
    return () => controller.abort();
  }, [binding, bindingKey, expire, requestedIncidentId, suppliedAssessment]);

  const worldId = queryParams.get("world_id")?.trim() ?? "";
  const correlationId = queryParams.get("correlation_id")?.trim() ?? "";
  const [timelineResult, setTimelineResult] = useState<{
    key: string;
    status: "ready" | "error";
    timeline: IncidentTimeline | null;
    error: string | null;
  } | null>(null);
  const timelineKey =
    worldId && correlationId ? JSON.stringify([worldId, correlationId]) : "";
  const currentTimelineResult =
    timelineKey && timelineResult?.key === timelineKey ? timelineResult : null;
  const timeline = currentTimelineResult?.timeline ?? null;
  const timelineState = !timelineKey
    ? "idle"
    : (currentTimelineResult?.status ?? "loading");
  const timelineError = currentTimelineResult?.error ?? null;

  useEffect(() => {
    if (!worldId || !correlationId) return;
    const controller = new AbortController();
    const key = JSON.stringify([worldId, correlationId]);
    void fetchIncidentTimeline(worldId, correlationId, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setTimelineResult({
          key,
          status: "ready",
          timeline: result,
          error: null,
        });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof IncidentTimelineError && error.status === 401)
          expire();
        setTimelineResult({
          key,
          status: "error",
          timeline: null,
          error:
            error instanceof Error ? error.message : "Timeline is unavailable.",
        });
      });
    return () => controller.abort();
  }, [worldId, correlationId, expire]);
      });
    return () => controller.abort();
  }, [worldId, correlationId, expire]);

  function openTimeline(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const next = new URLSearchParams(queryParams);
    next.set("world_id", String(data.get("world_id") ?? "").trim());
    next.set("correlation_id", String(data.get("correlation_id") ?? "").trim());
    setQueryParams(next);
  }

  function exportTimeline() {
    if (!timeline) return;
    const blob = new Blob([JSON.stringify(timeline, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `incident-timeline-${timeline.meta.correlation_id}.json`;
    anchor.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="page-stack investigation-page">
      <header className="page-heading">
        <div>
          <p className="eyebrow">Incident response</p>
          <h1>Investigation workspace</h1>
          <p className="page-description">
            Review hypotheses, evidence, conflicts, and unresolved questions.
          </p>
        </div>
        {incidentId ? (
          <code className="rca-incident-chip">{incidentId}</code>
        ) : null}
      </header>
      <section
        className="card incident-timeline"
        aria-labelledby="timeline-heading"
      >
        <div className="incident-timeline-heading">
          <div>
            <p className="eyebrow">Correlated audit history</p>
            <h2 id="timeline-heading">Incident and decision timeline</h2>
          </div>
          {timeline ? (
            <button
              className="button button-secondary"
              type="button"
              onClick={exportTimeline}
            >
              Export review JSON
            </button>
          ) : null}
        </div>
        <form className="incident-timeline-query" onSubmit={openTimeline}>
          <label>
            World ID
            <input
              name="world_id"
              defaultValue={worldId}
              required
              maxLength={128}
            />
          </label>
          <label>
            Correlation ID
            <input
              name="correlation_id"
              defaultValue={correlationId}
              required
              maxLength={256}
            />
          </label>
          <button className="button button-primary" type="submit">
            Load history
          </button>
        </form>
        {timelineState === "loading" ? (
          <p role="status">Loading authenticated history…</p>
        ) : null}
        {timelineState === "error" ? (
          <p className="timeline-error" role="alert">
            {timelineError}
          </p>
        ) : null}
        {timelineState === "ready" && timeline ? (
          <>
            <p className="timeline-provenance">
              Read-only composition · {timeline.meta.sources.join(", ")} ·
              captured {timeline.meta.generated_at}
            </p>
            <div
              className="timeline-cross-records"
              aria-label="Related records"
            >
              {timeline.records.map((record) => (
                <article
                  className="timeline-record"
                  key={`${record.workflow_id}:${record.run_id}`}
                >
                  <h3>Action and plan binding</h3>
                  <dl>
                    <div>
                      <dt>Workflow</dt>
                      <dd>
                        <Link
                          to={`/investigation?world_id=${encodeURIComponent(worldId)}&correlation_id=${encodeURIComponent(correlationId)}`}
                        >
                          {record.workflow_id} / {record.run_id}
                        </Link>
                      </dd>
                    </div>
                    <div>
                      <dt>Proposal</dt>
                      <dd>
                        <Link
                          to={`/planning?proposal_id=${encodeURIComponent(record.proposal_id)}`}
                        >
                          {record.proposal_id} · {record.proposal_revision}
                        </Link>
                      </dd>
                    </div>
                    <div>
                      <dt>Plan</dt>
                      <dd>
                        <Link
                          to={`/planning?plan_id=${encodeURIComponent(record.plan_id)}`}
                        >
                          {record.plan_id}
                        </Link>
                      </dd>
                    </div>
                    <div>
                      <dt>Approval</dt>
                      <dd>
                        {record.approval_request_id ? (
                          <Link
                            to={`/approvals?approval_request_id=${encodeURIComponent(record.approval_request_id)}`}
                          >
                            {record.approval_request_id}
                          </Link>
                        ) : (
                          "No linked approval"
                        )}
                      </dd>
                    </div>
                    <div>
                      <dt>Command</dt>
                      <dd>
                        <code>{record.command_digest}</code>
                      </dd>
                    </div>
                    <div>
                      <dt>Outcome</dt>
                      <dd>
                        {record.outcome
                          ? `${String(record.outcome["state"] ?? "Observed")} · effect verified: ${String(record.outcome["effect_verified"] ?? "unknown")}`
                          : "No outcome recorded"}
                      </dd>
                    </div>
                    <div>
                      <dt>Projection digest</dt>
                      <dd>
                        <code>{record.content_digest}</code>
                      </dd>
                    </div>
                  </dl>
                </article>
              ))}
            </div>
            {timeline.events.length === 0 ? (
              <p>No workflow events match this world and correlation.</p>
            ) : (
              <ol className="incident-timeline-events">
                {timeline.events.map((event) => (
                  <li
                    key={`${event.workflow_id}:${event.run_id}:${event.sequence}`}
                  >
                    <time dateTime={event.occurred_at}>
                      {new Date(event.occurred_at).toLocaleString()}
                    </time>
                    <div>
                      <strong>{event.state}</strong>
                      <span>{event.summary}</span>
                      <small>
                        {event.actor_kind}
                        {event.wait_reason ? ` · ${event.wait_reason}` : ""}
                      </small>
                      {event.evidence_ref ? (
                        <code>{event.evidence_ref}</code>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ol>
            )}
            <p className="timeline-source-limit">
              Observation and RCA evidence appear only when their producer
              records are linked to this correlation by an authenticated source.
            </p>
          </>
        ) : null}
      </section>
      {assessment ? (
        <RootCauseAssessmentView
          assessment={assessment}
          onOpenEvidence={onOpenEvidence}
        />
      ) : (
        <section
          className="card rca-unavailable"
          aria-label="Root cause assessment"
          aria-live="polite"
        >
          <span className="rca-unavailable-mark" aria-hidden="true">
            {state === "loading" ? "…" : "?"}
          </span>
          <div>
            <h2>
              {state === "loading"
                ? "Loading assessment"
                : incidentId || binding
                  ? "Assessment unavailable"
                  : "Select an incident"}
            </h2>
            <p>
              {message ??
                (incidentId || binding
                  ? "No typed RootCauseAssessment is available for this exact run context. No cause is presented as confirmed."
                  : "Select an incident and its persisted run context to review an authenticated RootCauseAssessment.")}
            </p>
          </div>
        </section>
      )}
    </div>
  );
}
