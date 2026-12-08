import { useSearchParams } from "react-router-dom";

import { RootCauseAssessmentView } from "./RootCauseAssessmentView";
import type { InvestigationAssessmentView } from "./investigationViewModel";
import "./investigation.css";

export function InvestigationPage({
  assessment = null,
  onOpenEvidence,
}: {
  assessment?: InvestigationAssessmentView | null;
  onOpenEvidence?: ((evidenceRef: string) => void) | undefined;
} = {}) {
  const [searchParams] = useSearchParams();
  const incidentId =
    assessment?.incidentId ?? searchParams.get("incident_id")?.trim();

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
        >
          <span className="rca-unavailable-mark" aria-hidden="true">
            ?
          </span>
          <div>
            <h2>
              {incidentId ? "Assessment unavailable" : "Select an incident"}
            </h2>
            <p>
              {incidentId
                ? "Assessment data was not provided for this incident view. No cause is presented as confirmed."
                : "Select an incident to review its RootCauseAssessment and evidence."}
            </p>
          </div>
        </section>
      )}
    </div>
  );
}
