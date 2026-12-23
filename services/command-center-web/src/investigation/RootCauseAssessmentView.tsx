import type {
  EvidenceConflictView,
  EvidenceCardView,
  HypothesisView,
  InvestigationAssessmentView,
} from "./investigationViewModel";
import "./investigation.css";

function HypothesisStatus({
  value,
}: {
  value: HypothesisView["confidenceContext"];
}) {
  return <span className="rca-status">{value.replaceAll("_", " ")}</span>;
}

function EvidenceCard({
  evidence,
  onOpenEvidence,
}: {
  evidence: EvidenceCardView;
  onOpenEvidence?: ((evidenceRef: string) => void) | undefined;
}) {
  return (
    <article className="rca-evidence-card">
      <div className="rca-evidence-heading">
        <div>
          <p className="rca-evidence-kind">{evidence.kind}</p>
          <h4>{evidence.source}</h4>
        </div>
        <span className="rca-status">{evidence.kind.replaceAll("_", " ")}</span>
      </div>
      <p>{evidence.summary}</p>
      <dl className="rca-evidence-meta">
        <div>
          <dt>Evidence reference</dt>
          <dd>
            <code>{evidence.evidenceRef}</code>
          </dd>
        </div>
        <div>
          <dt>Entity</dt>
          <dd>{evidence.entity}</dd>
        </div>
        <div>
          <dt>Timestamp</dt>
          <dd>{evidence.timestamp ?? "Not an observation timestamp"}</dd>
        </div>
        <div>
          <dt>Provenance</dt>
          <dd>{evidence.provenance}</dd>
        </div>
      </dl>
      {onOpenEvidence ? (
        <button
          className="button button-quiet rca-evidence-link"
          type="button"
          onClick={() => onOpenEvidence(evidence.evidenceRef)}
        >
          Open source record <span aria-hidden="true">→</span>
        </button>
      ) : (
        <span className="rca-link-unavailable">
          Source navigation unavailable
        </span>
      )}
    </article>
  );
}

function EvidencePanel({
  title,
  items,
  onOpenEvidence,
}: {
  title: string;
  items: EvidenceCardView[];
  onOpenEvidence?: ((evidenceRef: string) => void) | undefined;
}) {
  return (
    <section className="rca-panel" aria-label={title}>
      <div className="rca-panel-heading">
        <h3>{title}</h3>
        <span>{items.length} references</span>
      </div>
      {items.length > 0 ? (
        <div className="rca-evidence-list">
          {items.map((item) => (
            <EvidenceCard
              key={item.evidenceRef}
              evidence={item}
              onOpenEvidence={onOpenEvidence}
            />
          ))}
        </div>
      ) : (
        <p className="rca-empty">No evidence references are listed.</p>
      )}
    </section>
  );
}

function HypothesisCard({ hypothesis }: { hypothesis: HypothesisView }) {
  return (
    <article className="rca-hypothesis-card">
      <div className="rca-hypothesis-heading">
        <code>{hypothesis.id}</code>
        <HypothesisStatus value={hypothesis.confidenceContext} />
      </div>
      <p>{hypothesis.statement}</p>
      <div className="rca-hypothesis-counts">
        <span>{hypothesis.supportingEvidenceRefs.length} supporting refs</span>
        <span>{hypothesis.counterEvidenceRefs.length} counter refs</span>
      </div>
      {hypothesis.alternativeStatements.length > 0 ? (
        <ul>
          {hypothesis.alternativeStatements.map((statement) => (
            <li key={statement}>{statement}</li>
          ))}
        </ul>
      ) : null}
    </article>
  );
}

function ListPanel({ title, items }: { title: string; items: string[] }) {
  return (
    <section className="rca-panel" aria-label={title}>
      <div className="rca-panel-heading">
        <h3>{title}</h3>
        <span>{items.length}</span>
      </div>
      {items.length > 0 ? (
        <ul className="rca-fact-list">
          {items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      ) : (
        <p className="rca-empty">None reported.</p>
      )}
    </section>
  );
}

function ConflictPanel({
  conflicts,
  onOpenEvidence,
}: {
  conflicts: EvidenceConflictView[];
  onOpenEvidence?: ((evidenceRef: string) => void) | undefined;
}) {
  return (
    <section className="rca-panel" aria-label="Conflicting evidence">
      <div className="rca-panel-heading">
        <h3>Conflicting evidence</h3>
        <span>{conflicts.length}</span>
      </div>
      {conflicts.length > 0 ? (
        <div className="rca-evidence-list">
          {conflicts.map((conflict) => (
            <article className="rca-hypothesis-card" key={conflict.conflictId}>
              <div className="rca-hypothesis-heading">
                <code>{conflict.conflictId}</code>
                <span className="rca-status">CONFLICT</span>
              </div>
              <p>{conflict.description}</p>
              <ul aria-label={`Evidence references for ${conflict.conflictId}`}>
                {conflict.evidenceRefs.map((reference) => (
                  <li key={reference}>
                    {onOpenEvidence ? (
                      <button
                        className="button button-quiet rca-evidence-link"
                        type="button"
                        onClick={() => onOpenEvidence(reference)}
                      >
                        Open source record <code>{reference}</code>
                      </button>
                    ) : (
                      <code>{reference}</code>
                    )}
                  </li>
                ))}
              </ul>
            </article>
          ))}
        </div>
      ) : (
        <p className="rca-empty">No conflicting evidence is reported.</p>
      )}
    </section>
  );
}

export function RootCauseAssessmentView({
  assessment,
  onOpenEvidence,
}: {
  assessment: InvestigationAssessmentView;
  onOpenEvidence?: ((evidenceRef: string) => void) | undefined;
}) {
  const insufficient =
    assessment.confidence === "INSUFFICIENT_EVIDENCE" ||
    assessment.primaryHypothesis === null;
  const primaryHypothesis =
    assessment.confidence === "INSUFFICIENT_EVIDENCE"
      ? null
      : assessment.primaryHypothesis;

  return (
    <div className="rca-workspace">
      <section className="rca-context" aria-label="Assessment context">
        <div>
          <span>Incident</span>
          <code>{assessment.incidentId}</code>
        </div>
        <div>
          <span>World</span>
          <code>{assessment.worldId}</code>
        </div>
        <div>
          <span>Base revision</span>
          <code>{assessment.baseRevision}</code>
        </div>
        <div>
          <span>Assessment confidence</span>
          <strong>{assessment.confidence}</strong>
        </div>
        <div>
          <span>Agent run</span>
          <code>{assessment.agentRunId}</code>
        </div>
        <div>
          <span>Simulation run / branch</span>
          <code>
            {assessment.runId} / {assessment.branchId}
          </code>
        </div>
      </section>

      {insufficient ? (
        <p className="rca-notice" role="status">
          Insufficient evidence to establish a primary root cause. Review the
          missing evidence and unresolved questions below.
        </p>
      ) : null}

      {primaryHypothesis ? (
        <section className="rca-primary" aria-label="Primary hypothesis">
          <div className="rca-primary-heading">
            <div>
              <p className="eyebrow">Primary hypothesis</p>
              <h2>{primaryHypothesis.statement}</h2>
            </div>
            <HypothesisStatus value={primaryHypothesis.confidenceContext} />
          </div>
          <p className="rca-authority-note">
            This is an evidence-based hypothesis, not a confirmed root cause.
          </p>
        </section>
      ) : null}

      {assessment.causalChain.length > 0 ? (
        <section className="rca-panel" aria-label="Causal chain">
          <div className="rca-panel-heading">
            <h3>Causal chain</h3>
            <span>{assessment.causalChain.length} steps</span>
          </div>
          <ol className="rca-causal-chain">
            {assessment.causalChain.map((step, index) => (
              <li key={`${index}-${step}`}>
                <span>{String(index + 1).padStart(2, "0")}</span>
                {step}
              </li>
            ))}
          </ol>
        </section>
      ) : null}

      <div className="rca-two-column">
        <EvidencePanel
          title="Supporting evidence"
          items={assessment.supportingEvidence}
          onOpenEvidence={onOpenEvidence}
        />
        <EvidencePanel
          title="Counter-evidence"
          items={assessment.counterEvidence}
          onOpenEvidence={onOpenEvidence}
        />
      </div>

      {assessment.documentaryEvidence.length > 0 ? (
        <EvidencePanel
          title="Documentary references (relevance only)"
          items={assessment.documentaryEvidence}
          onOpenEvidence={onOpenEvidence}
        />
      ) : null}

      <ConflictPanel
        conflicts={assessment.conflicts}
        onOpenEvidence={onOpenEvidence}
      />

      <section className="rca-panel" aria-label="Alternative hypotheses">
        <div className="rca-panel-heading">
          <h3>Alternative hypotheses</h3>
          <span>{assessment.alternatives.length}</span>
        </div>
        {assessment.alternatives.length > 0 ? (
          <div className="rca-alternative-list">
            {assessment.alternatives.map((alternative) => (
              <HypothesisCard key={alternative.id} hypothesis={alternative} />
            ))}
          </div>
        ) : (
          <p className="rca-empty">No alternative hypotheses are reported.</p>
        )}
      </section>

      <div className="rca-two-column">
        <ListPanel title="Unknowns" items={assessment.unknowns} />
        <ListPanel
          title="Missing evidence"
          items={assessment.missingEvidence}
        />
      </div>
    </div>
  );
}
