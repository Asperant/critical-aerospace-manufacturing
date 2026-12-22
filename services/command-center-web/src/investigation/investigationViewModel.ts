/**
 * Render-only projection of the canonical RootCauseAssessment and Evidence
 * fields. This is not a wire contract; the BFF adapts IC-AI-003 into this view.
 */
export type AssessmentConfidence = "HIGH" | "MEDIUM" | "LOW" | "INSUFFICIENT";

export type HypothesisStatus =
  "PROPOSED" | "SUPPORTED" | "WEAKLY_SUPPORTED" | "CONTRADICTED" | "UNRESOLVED";

export interface EvidenceCardView {
  evidenceRef: string;
  kind: string;
  source: string;
  entity: string;
  timestamp: string;
  freshness: string;
  summary: string;
  provenance: string;
}

export interface HypothesisView {
  id: string;
  statement: string;
  status: HypothesisStatus;
  supportingEvidenceRefs: string[];
  counterEvidenceRefs: string[];
  unknowns: string[];
}

export interface EvidenceConflictView {
  conflictId: string;
  evidenceRefs: string[];
  description: string;
}

export interface InvestigationAssessmentView {
  incidentId: string;
  worldId: string;
  baseRevision: string;
  confidence: AssessmentConfidence;
  primaryHypothesis: HypothesisView | null;
  causalChain: string[];
  supportingEvidence: EvidenceCardView[];
  counterEvidence: EvidenceCardView[];
  conflicts: EvidenceConflictView[];
  alternatives: HypothesisView[];
  unknowns: string[];
  missingEvidence: string[];
  recommendation: { reference: string; statement: string } | null;
}
