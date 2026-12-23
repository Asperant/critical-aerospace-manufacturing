/** Render-only projection of canonical AI RootCauseAssessment v1 and v2 output. */
export type AssessmentConfidence =
  "HIGH" | "MODERATE" | "LOW" | "UNASSESSED" | "INSUFFICIENT_EVIDENCE";

export interface EvidenceCardView {
  evidenceId: string;
  evidenceRef: string;
  kind: string;
  source: string;
  entity: string;
  timestamp: string | null;
  summary: string;
  provenance: string;
}

export interface HypothesisView {
  id: string;
  rank: number;
  statement: string;
  confidenceContext: Exclude<AssessmentConfidence, "INSUFFICIENT_EVIDENCE">;
  supportingEvidenceRefs: string[];
  counterEvidenceRefs: string[];
  alternativeStatements: string[];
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
  agentRunId: string;
  runId: string;
  branchId: string;
  confidence: AssessmentConfidence;
  primaryHypothesis: HypothesisView | null;
  causalChain: string[];
  supportingEvidence: EvidenceCardView[];
  documentaryEvidence: EvidenceCardView[];
  counterEvidence: EvidenceCardView[];
  conflicts: EvidenceConflictView[];
  alternatives: HypothesisView[];
  unknowns: string[];
  missingEvidence: string[];
  recommendation: null;
}

type CanonicalConfidence = HypothesisView["confidenceContext"];

interface CanonicalEvidence {
  evidence_id: string;
  source_type: string;
  source_reference: string;
  source_revision: string;
  world_id: string;
  observed_at: string;
  summary: string;
}

interface CanonicalHypothesis {
  hypothesis_id: string;
  rank: number;
  statement: string;
  supporting_evidence_ids: string[];
  counter_evidence_ids: string[];
  confidence_context: CanonicalConfidence;
  alternatives: string[];
}

interface CanonicalEvidenceGap {
  source_type: string;
  status: "MISSING" | "UNAVAILABLE" | "FAILED" | "NOT_EVALUATED" | "STALE";
  reason: string;
}

interface CanonicalConflict {
  conflict_id: string;
  evidence_ids: string[];
  description: string;
}

interface CanonicalDocumentaryEvidence {
  evidence_class: "DOCUMENTARY";
  evidence_id: string;
  corpus_version_id: string;
  document_id: string;
  document_version_id: string;
  chunk_id: string;
  section_path: string[];
  source_location: string;
  authority_class: string;
  effective_status: string;
  retrieval_method: string;
  rank: number;
  relevance_score: number;
  score_semantics: "RELEVANCE_ONLY";
  content_sha256: string;
  excerpt: string;
  retrieval_profile_id: string;
}

interface CanonicalAssessment {
  contract_version:
    | "ai.root-cause-assessment.v1"
    | "ai.root-cause-assessment.v2";
  assessment_id: string;
  incident_id: string;
  world_id: string;
  base_revision: string;
  evidence_set_sha256: string;
  status: "ASSESSMENT_READY" | "INSUFFICIENT_EVIDENCE";
  hypotheses: CanonicalHypothesis[];
  evidence: CanonicalEvidence[];
  evidence_gaps: CanonicalEvidenceGap[];
  conflicts: CanonicalConflict[];
  created_at: string;
  documentary_evidence?: CanonicalDocumentaryEvidence[];
  documentary_evidence_set_sha256?: string;
}

export interface AgentRunBinding {
  agentRunId: string;
  runId: string;
  branchId: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim() !== "";
}

function isTextArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every(isText);
}

function isConfidence(value: unknown): value is CanonicalConfidence {
  return ["HIGH", "MODERATE", "LOW", "UNASSESSED"].includes(String(value));
}

function isEvidence(value: unknown): value is CanonicalEvidence {
  return (
    isRecord(value) &&
    isText(value.evidence_id) &&
    isText(value.source_type) &&
    isText(value.source_reference) &&
    isText(value.source_revision) &&
    isText(value.world_id) &&
    isText(value.observed_at) &&
    isText(value.summary)
  );
}

function isHypothesis(value: unknown): value is CanonicalHypothesis {
  return (
    isRecord(value) &&
    isText(value.hypothesis_id) &&
    typeof value.rank === "number" &&
    Number.isInteger(value.rank) &&
    value.rank > 0 &&
    isText(value.statement) &&
    isTextArray(value.supporting_evidence_ids) &&
    isTextArray(value.counter_evidence_ids) &&
    isConfidence(value.confidence_context) &&
    isTextArray(value.alternatives)
  );
}

function isEvidenceGap(value: unknown): value is CanonicalEvidenceGap {
  return (
    isRecord(value) &&
    isText(value.source_type) &&
    ["MISSING", "UNAVAILABLE", "FAILED", "NOT_EVALUATED", "STALE"].includes(
      String(value.status),
    ) &&
    isText(value.reason)
  );
}

function isConflict(value: unknown): value is CanonicalConflict {
  return (
    isRecord(value) &&
    isText(value.conflict_id) &&
    isTextArray(value.evidence_ids) &&
    value.evidence_ids.length >= 2 &&
    isText(value.description)
  );
}

function isDocumentaryEvidence(
  value: unknown,
): value is CanonicalDocumentaryEvidence {
  return (
    isRecord(value) &&
    value.evidence_class === "DOCUMENTARY" &&
    isText(value.evidence_id) &&
    isText(value.corpus_version_id) &&
    isText(value.document_id) &&
    isText(value.document_version_id) &&
    isText(value.chunk_id) &&
    isTextArray(value.section_path) &&
    value.section_path.length > 0 &&
    isText(value.source_location) &&
    isText(value.authority_class) &&
    isText(value.effective_status) &&
    isText(value.retrieval_method) &&
    typeof value.rank === "number" &&
    Number.isInteger(value.rank) &&
    value.rank > 0 &&
    typeof value.relevance_score === "number" &&
    Number.isFinite(value.relevance_score) &&
    value.score_semantics === "RELEVANCE_ONLY" &&
    typeof value.content_sha256 === "string" &&
    /^[0-9a-f]{64}$/.test(value.content_sha256) &&
    isText(value.excerpt) &&
    isText(value.retrieval_profile_id)
  );
}

function isCanonicalAssessment(value: unknown): value is CanonicalAssessment {
  if (!isRecord(value)) return false;
  const status = value.status;
  const hypotheses = value.hypotheses;
  const evidence = value.evidence;
  const gaps = value.evidence_gaps;
  const conflicts = value.conflicts;
  const hasDocumentaryEvidence =
    Object.hasOwn(value, "documentary_evidence") ||
    Object.hasOwn(value, "documentary_evidence_set_sha256");
  const documentary = value.documentary_evidence;
  const documentaryBindingValid =
    value.contract_version === "ai.root-cause-assessment.v1"
      ? !hasDocumentaryEvidence
      : !hasDocumentaryEvidence ||
        (Array.isArray(documentary) &&
          documentary.every(isDocumentaryEvidence) &&
          typeof value.documentary_evidence_set_sha256 === "string" &&
          /^[0-9a-f]{64}$/.test(value.documentary_evidence_set_sha256));
  return (
    (value.contract_version === "ai.root-cause-assessment.v1" ||
      value.contract_version === "ai.root-cause-assessment.v2") &&
    documentaryBindingValid &&
    isText(value.assessment_id) &&
    isText(value.incident_id) &&
    isText(value.world_id) &&
    isText(value.base_revision) &&
    typeof value.evidence_set_sha256 === "string" &&
    /^[0-9a-f]{64}$/.test(value.evidence_set_sha256) &&
    (status === "ASSESSMENT_READY" || status === "INSUFFICIENT_EVIDENCE") &&
    Array.isArray(hypotheses) &&
    hypotheses.every(isHypothesis) &&
    (status === "ASSESSMENT_READY"
      ? hypotheses.length > 0
      : hypotheses.length === 0) &&
    Array.isArray(evidence) &&
    evidence.every(isEvidence) &&
    evidence.every((item) => item.world_id === value.world_id) &&
    Array.isArray(gaps) &&
    gaps.every(isEvidenceGap) &&
    Array.isArray(conflicts) &&
    conflicts.every(isConflict) &&
    isText(value.created_at)
  );
}

function sourceLabel(sourceType: string): string {
  return sourceType.replaceAll("_", " ").toLowerCase();
}

/**
 * Accept only the canonical typed RCA object. Generic AgentRun output is
 * intentionally ignored; the BFF validates the RCA schema and server-bound
 * world before this projection is constructed.
 */
export function toInvestigationAssessmentView(
  output: unknown,
  binding: AgentRunBinding,
  expectedIncidentId?: string,
): InvestigationAssessmentView | null {
  if (!isCanonicalAssessment(output)) return null;
  if (
    expectedIncidentId !== undefined &&
    output.incident_id !== expectedIncidentId
  )
    return null;
  const evidenceById = new Map(
    output.evidence.map((item) => [item.evidence_id, item]),
  );
  const documentaryById = new Map(
    (output.documentary_evidence ?? []).map((item) => [item.evidence_id, item]),
  );
  const allEvidenceReferences = [
    ...output.hypotheses.flatMap((item) => [
      ...item.supporting_evidence_ids,
      ...item.counter_evidence_ids,
    ]),
    ...output.conflicts.flatMap((item) => item.evidence_ids),
  ];
  if (
    allEvidenceReferences.some(
      (reference) =>
        !evidenceById.has(reference) && !documentaryById.has(reference),
    )
  )
    return null;

  const toEvidenceCard = (item: CanonicalEvidence): EvidenceCardView => ({
    evidenceId: item.evidence_id,
    evidenceRef: item.source_reference,
    kind: item.source_type,
    source: sourceLabel(item.source_type),
    entity: item.source_reference,
    timestamp: item.observed_at,
    summary: item.summary,
    provenance: item.source_revision,
  });
  const sourceReference = (evidenceId: string) => {
    const operational = evidenceById.get(evidenceId);
    if (operational) return operational.source_reference;
    const documentary = documentaryById.get(evidenceId);
    return documentary
      ? `${documentary.document_version_id}#${documentary.chunk_id}`
      : evidenceId;
  };
  const hypotheses = [...output.hypotheses]
    .sort((left, right) => left.rank - right.rank)
    .map((item): HypothesisView => ({
      id: item.hypothesis_id,
      rank: item.rank,
      statement: item.statement,
      confidenceContext: item.confidence_context,
      supportingEvidenceRefs: item.supporting_evidence_ids.map(sourceReference),
      counterEvidenceRefs: item.counter_evidence_ids.map(sourceReference),
      alternativeStatements: item.alternatives,
    }));
  const supportingIds = new Set(
    output.hypotheses.flatMap((item) => item.supporting_evidence_ids),
  );
  const counterIds = new Set(
    output.hypotheses.flatMap((item) => item.counter_evidence_ids),
  );

  return {
    incidentId: output.incident_id,
    worldId: output.world_id,
    baseRevision: output.base_revision,
    agentRunId: binding.agentRunId,
    runId: binding.runId,
    branchId: binding.branchId,
    confidence: hypotheses[0]?.confidenceContext ?? "INSUFFICIENT_EVIDENCE",
    primaryHypothesis: hypotheses[0] ?? null,
    causalChain: [],
    supportingEvidence: output.evidence
      .filter((item) => supportingIds.has(item.evidence_id))
      .map(toEvidenceCard),
    documentaryEvidence: (output.documentary_evidence ?? []).map((item) => ({
      evidenceId: item.evidence_id,
      evidenceRef: sourceReference(item.evidence_id),
      kind: "DOCUMENTARY",
      source: "documentary reference",
      entity: item.document_id,
      timestamp: null,
      summary: item.excerpt,
      provenance: `${item.authority_class}; ${item.effective_status}; RELEVANCE_ONLY; profile ${item.retrieval_profile_id}`,
    })),
    counterEvidence: output.evidence
      .filter((item) => counterIds.has(item.evidence_id))
      .map(toEvidenceCard),
    conflicts: output.conflicts.map((item) => ({
      conflictId: item.conflict_id,
      evidenceRefs: item.evidence_ids.map(sourceReference),
      description: item.description,
    })),
    alternatives: hypotheses.slice(1),
    unknowns: output.evidence_gaps
      .filter((gap) => gap.status !== "MISSING")
      .map(
        (gap) =>
          `${sourceLabel(gap.source_type)} (${gap.status}): ${gap.reason}`,
      ),
    missingEvidence: output.evidence_gaps
      .filter((gap) => gap.status === "MISSING")
      .map((gap) => `${sourceLabel(gap.source_type)}: ${gap.reason}`),
    recommendation: null,
  };
}
