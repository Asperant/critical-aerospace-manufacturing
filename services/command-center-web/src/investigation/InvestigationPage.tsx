import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { AgentRunReadError, readAiAgentRun } from "./agentRunClient";
import { RootCauseAssessmentView } from "./RootCauseAssessmentView";
import { useSessionActions } from "../session/SessionProvider";
import {
  toInvestigationAssessmentView,
  type InvestigationAssessmentView,
} from "./investigationViewModel";
import "./investigation.css";

type LoadState = "idle" | "loading" | "ready" | "unavailable";

export function InvestigationPage({
  assessment: suppliedAssessment,
  onOpenEvidence,
}: {
  assessment?: InvestigationAssessmentView | null;
  onOpenEvidence?: ((evidenceRef: string) => void) | undefined;
} = {}) {
  const [searchParams] = useSearchParams();
  const { expire } = useSessionActions();
  const [assessment, setAssessment] = useState<InvestigationAssessmentView | null>(
    suppliedAssessment ?? null,
  );
  const [state, setState] = useState<LoadState>(
    suppliedAssessment ? "ready" : "idle",
  );
  const [message, setMessage] = useState<string | null>(null);
  const incidentId =
    assessment?.incidentId ?? searchParams.get("incident_id")?.trim();
  const binding = useMemo(() => {
    const agentRunId = searchParams.get("agent_run_id")?.trim() ?? "";
    const runId = searchParams.get("run_id")?.trim() ?? "";
    const branchId = searchParams.get("branch_id")?.trim() ?? "";
    return agentRunId && runId && branchId
      ? { agentRunId, runId, branchId }
      : null;
  }, [searchParams]);

  useEffect(() => {
    if (suppliedAssessment !== undefined) {
      setAssessment(suppliedAssessment);
      setState(suppliedAssessment ? "ready" : "unavailable");
      return;
    }
    if (!binding) {
      setAssessment(null);
      setState("idle");
      setMessage(null);
      return;
    }
    const controller = new AbortController();
    setAssessment(null);
    setState("loading");
    setMessage(null);
    void readAiAgentRun(binding, controller.signal).then(
      (run) => {
        if (controller.signal.aborted) return;
        const view =
          run.state === "COMPLETED"
            ? toInvestigationAssessmentView(
                run.output,
                binding,
                searchParams.get("incident_id")?.trim() || undefined,
              )
            : null;
        setAssessment(view);
        setState(view ? "ready" : "unavailable");
        if (!view)
          setMessage(
            run.state === "COMPLETED"
              ? "This persisted run has no typed RootCauseAssessment. Generic AI output is not displayed as an RCA."
              : "This persisted AgentRun did not complete successfully; its output is unavailable as an RCA.",
          );
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof AgentRunReadError && error.kind === "unauthenticated")
          expire();
        setAssessment(null);
        setState("unavailable");
        setMessage(
          error instanceof Error
            ? error.message
            : "The persisted assessment is unavailable.",
        );
      },
    );
    return () => controller.abort();
  }, [binding, expire, searchParams, suppliedAssessment]);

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
        {incidentId ? <code className="rca-incident-chip">{incidentId}</code> : null}
      </header>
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
