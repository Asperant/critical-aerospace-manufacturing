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
  const [searchParams] = useSearchParams();
  const { expire } = useSessionActions();
  const [loaded, setLoaded] = useState<LoadedAssessment | null>(null);
  const requestedIncidentId =
    searchParams.get("incident_id")?.trim() || undefined;
  const binding = useMemo(() => {
    const agentRunId = searchParams.get("agent_run_id")?.trim() ?? "";
    const runId = searchParams.get("run_id")?.trim() ?? "";
    const branchId = searchParams.get("branch_id")?.trim() ?? "";
    return agentRunId && runId && branchId
      ? { agentRunId, runId, branchId }
      : null;
  }, [searchParams]);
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
