import { useEffect, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";

import {
  fetchIncidentTimeline,
  IncidentTimelineError,
} from "../investigation/timelineClient";
import { useSessionActions } from "../session/SessionProvider";
import {
  toWorkflowProgressView,
  WorkflowBindingError,
  type WorkflowProgressView,
  type WorkflowRunView,
} from "./workflowProgressViewModel";
import { WorldSnapshot } from "./WorldSnapshot";
import "./workflow.css";

type Result =
  | { key: string; status: "ready"; progress: WorkflowProgressView }
  | { key: string; status: "error"; message: string };

const UNVERIFIED_NOTE =
  "Only a Verified effect outcome means the action's effect took place. Accepted, unknown, missing or unrecognised outcomes are unverified.";

function notEstablished(run: WorkflowRunView): string {
  return run.sequence === "INCOMPLETE"
    ? "Not established (event sequence is incomplete)"
    : "Not established (event order is inconsistent)";
}

function RunCard({
  run,
  worldId,
  correlationId,
}: {
  run: WorkflowRunView;
  worldId: string;
  correlationId: string;
}) {
  const { outcome, record } = run;
  const badge = outcome.verified ? "✓" : outcome.kind === "ABSENT" ? "–" : "!";
  return (
    <article className="workflow-run" aria-label={`Run ${run.runId}`}>
      <header className="workflow-run-heading">
        <div>
          <h3>Run {run.runId}</h3>
          <p className="workflow-ids">
            Workflow <code>{run.workflowId}</code> · Action{" "}
            <code>{run.actionId}</code>
          </p>
        </div>
        <span
          className="workflow-verification"
          data-verified={run.verified ? "true" : "false"}
        >
          {run.verified ? "Effect verified" : "Effect not verified"}
        </span>
      </header>

      <section
        className="workflow-outcome"
        data-outcome={outcome.kind}
        aria-label="Automation outcome"
      >
        <p className="workflow-outcome-label">
          <span aria-hidden="true">{badge}</span> {outcome.label}
        </p>
        <p>{outcome.explanation}</p>
        {outcome.kind !== "ABSENT" &&
        outcome.kind !== "UNSUPPORTED" &&
        outcome.kind !== "MALFORMED" &&
        outcome.kind !== "CONTRADICTORY" ? (
          <dl className="workflow-facts">
            <div>
              <dt>Terminal</dt>
              <dd>{outcome.terminal ? "Yes" : "No"}</dd>
            </div>
            <div>
              <dt>Attempts</dt>
              <dd>{outcome.attempts}</dd>
            </div>
            <div>
              <dt>Core result</dt>
              <dd>{outcome.coreOutcome ?? "None recorded"}</dd>
            </div>
            <div>
              <dt>Core event</dt>
              <dd>{outcome.coreEventId ?? "None recorded"}</dd>
            </div>
            <div>
              <dt>Twin status</dt>
              <dd>{outcome.twinStatus ?? "None recorded"}</dd>
            </div>
            <div>
              <dt>Reasons</dt>
              <dd>
                {outcome.reasons.length ? outcome.reasons.join(", ") : "None"}
              </dd>
            </div>
          </dl>
        ) : null}
      </section>

      {run.issues.length ? (
        <ul className="workflow-issues" aria-label="Run findings">
          {run.issues.map((issue) => (
            <li key={issue}>{issue}</li>
          ))}
        </ul>
      ) : null}

      <dl className="workflow-facts">
        <div>
          <dt>Latest state</dt>
          <dd>
            {run.latestState ??
              (run.events.length ? notEstablished(run) : "No events recorded")}
          </dd>
        </div>
        <div>
          <dt>Waiting on</dt>
          <dd>
            {run.latestWaitReason ??
              (run.sequence === "COMPLETE"
                ? "Nothing recorded"
                : notEstablished(run))}
          </dd>
        </div>
        {record ? (
          <>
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
              <dt>Command digest</dt>
              <dd>
                <code>{record.command_digest}</code>
              </dd>
            </div>
          </>
        ) : null}
      </dl>

      <h4>Event progress</h4>
      {run.events.length === 0 ? (
        <p>No workflow events are recorded for this run.</p>
      ) : (
        <ol
          className="workflow-events"
          aria-label={`Events of run ${run.runId}`}
        >
          {run.events.map((event, index) => (
            <li key={`${event.sequence}:${index}`}>
              {event.timeReadable ? (
                <time dateTime={event.occurredAt}>
                  {new Date(event.occurredAt).toLocaleString()}
                </time>
              ) : (
                <span>{event.occurredAt} (time not readable)</span>
              )}
              <div>
                <strong>
                  {event.sequence}. {event.state}
                </strong>
                <span>{event.summary}</span>
                <small>
                  {event.actorKind}
                  {event.waitReason ? ` · waiting on ${event.waitReason}` : ""}
                </small>
                {event.evidenceRef ? <code>{event.evidenceRef}</code> : null}
              </div>
            </li>
          ))}
        </ol>
      )}
      <p className="workflow-run-links">
        <Link
          to={`/investigation?world_id=${encodeURIComponent(worldId)}&correlation_id=${encodeURIComponent(correlationId)}`}
        >
          Open this correlation in the investigation workspace
        </Link>
      </p>
    </article>
  );
}

export function WorkflowProgressPage() {
  const [params, setParams] = useSearchParams();
  const { expire } = useSessionActions();
  const worldId = params.get("world_id")?.trim() ?? "";
  const correlationId = params.get("correlation_id")?.trim() ?? "";
  const key =
    worldId && correlationId ? JSON.stringify([worldId, correlationId]) : "";
  const [result, setResult] = useState<Result | null>(null);
  const current = key && result?.key === key ? result : null;
  const state = !key ? "idle" : (current?.status ?? "loading");

  useEffect(() => {
    if (!worldId || !correlationId) return;
    const controller = new AbortController();
    const lookup = JSON.stringify([worldId, correlationId]);
    void fetchIncidentTimeline(worldId, correlationId, controller.signal)
      .then((timeline) => {
        if (controller.signal.aborted) return;
        setResult({
          key: lookup,
          status: "ready",
          progress: toWorkflowProgressView(timeline, {
            worldId,
            correlationId,
          }),
        });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof IncidentTimelineError && error.status === 401)
          expire();
        setResult({
          key: lookup,
          status: "error",
          message:
            error instanceof IncidentTimelineError ||
            error instanceof WorkflowBindingError
              ? error.message
              : "Workflow progress is unavailable.",
        });
      });
    return () => controller.abort();
  }, [worldId, correlationId, expire]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setParams({
      world_id: String(data.get("world_id") ?? "").trim(),
      correlation_id: String(data.get("correlation_id") ?? "").trim(),
    });
  }

  const progress = current?.status === "ready" ? current.progress : null;
  return (
    <div className="page-stack workflow-page">
      <header className="page-heading">
        <div>
          <p className="eyebrow">Automation</p>
          <h1>Workflow progress</h1>
          <p className="page-description">
            Follow what happened to a protected action and whether its effect
            was verified. Read-only.
          </p>
        </div>
      </header>

      <section
        className="card workflow-lookup"
        aria-labelledby="lookup-heading"
      >
        <h2 id="lookup-heading">Look up by world and correlation</h2>
        <p className="workflow-scope">
          This is a lookup by <code>world_id</code> and{" "}
          <code>correlation_id</code>, not a global workflow list. It shows only
          the runs recorded for that exact pair.
        </p>
        <form className="workflow-query" onSubmit={submit}>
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
            Load workflow progress
          </button>
        </form>
      </section>

      <section
        className="card workflow-results"
        aria-label="Workflow progress results"
      >
        {state === "idle" ? (
          <p>
            Enter a world and a correlation to read the workflow history
            recorded for them. Nothing is shown until you do.
          </p>
        ) : null}
        {state === "loading" ? (
          <p role="status">Loading authenticated workflow history…</p>
        ) : null}
        {current?.status === "error" ? (
          <p className="workflow-error" role="alert">
            {current.message} No workflow progress is shown, and no effect is
            assumed or verified.
          </p>
        ) : null}
        {progress && progress.empty ? (
          <div role="status">
            <h2>No workflow history</h2>
            <p>
              Nothing is recorded for world <code>{progress.worldId}</code> and
              correlation <code>{progress.correlationId}</code>. That is not
              evidence that nothing happened, and no effect is verified.
            </p>
          </div>
        ) : null}
        {progress && !progress.empty ? (
          <>
            <div className="workflow-summary">
              <h2>
                {progress.runs.length}{" "}
                {progress.runs.length === 1 ? "run" : "runs"} ·{" "}
                {progress.verifiedRuns} verified
              </h2>
              <p className="workflow-provenance">
                World <code>{progress.worldId}</code> · correlation{" "}
                <code>{progress.correlationId}</code> · read-only composition ·{" "}
                {progress.sources.join(", ")} · captured {progress.generatedAt}
              </p>
              <p className="workflow-legend">{UNVERIFIED_NOTE}</p>
            </div>
            {progress.runs.map((run) => (
              <RunCard
                key={run.key}
                run={run}
                worldId={progress.worldId}
                correlationId={progress.correlationId}
              />
            ))}
          </>
        ) : null}
      </section>

      <WorldSnapshot worldId={worldId} correlationId={correlationId} />
    </div>
  );
}
