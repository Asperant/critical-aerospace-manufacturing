import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { RootCauseAssessmentView } from "./RootCauseAssessmentView";
import type { InvestigationAssessmentView } from "./investigationViewModel";

const assessment: InvestigationAssessmentView = {
  incidentId: "INC-17",
  worldId: "WORLD-7",
  baseRevision: "twin-r42",
  confidence: "MEDIUM",
  primaryHypothesis: {
    id: "HYP-1",
    statement: "Tool wear may have contributed to the dimensional drift.",
    status: "WEAKLY_SUPPORTED",
    supportingEvidenceRefs: ["telemetry:TEL-44"],
    counterEvidenceRefs: ["metrology:MEAS-81"],
    unknowns: ["The tool change record has not been reconciled."],
  },
  causalChain: [
    "Tool wear increased vibration",
    "Vibration preceded dimensional drift",
  ],
  supportingEvidence: [
    {
      evidenceRef: "telemetry:TEL-44",
      kind: "TelemetryEvidence",
      source: "Machine telemetry",
      entity: "CNC-04",
      timestamp: "2026-12-08T10:00:00Z",
      freshness: "FRESH",
      summary: "Vibration rose during the preceding operation.",
      provenance: "telemetry-run-44",
    },
  ],
  counterEvidence: [
    {
      evidenceRef: "metrology:MEAS-81",
      kind: "MetrologyEvidence",
      source: "Intermediate metrology",
      entity: "LOT-17",
      timestamp: "2026-12-08T10:10:00Z",
      freshness: "FRESH",
      summary: "The prior measurement was within tolerance.",
      provenance: "inspection-record-81",
    },
  ],
  conflicts: [
    {
      conflictId: "CONFLICT-1",
      evidenceRefs: ["telemetry:TEL-44", "metrology:MEAS-81"],
      description:
        "Telemetry indicates drift while the intermediate measurement remains within tolerance.",
    },
  ],
  alternatives: [],
  unknowns: ["The next tool inspection result is not available."],
  missingEvidence: ["Tool inspection", "Maintenance work history"],
  recommendation: {
    reference: "recommendation:REC-17",
    statement: "Review the affected lot before the next route operation.",
  },
};

describe("RootCauseAssessmentView", () => {
  it("separates the primary hypothesis, counter-evidence, confidence, and proposal", () => {
    render(<RootCauseAssessmentView assessment={assessment} />);

    expect(screen.getByText("MEDIUM")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Tool wear may have contributed to the dimensional drift.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Counter-evidence")).toHaveTextContent(
      "The prior measurement was within tolerance.",
    );
    expect(
      screen.getByText(
        "This is an evidence-based hypothesis, not a confirmed root cause.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByLabelText("Operational recommendation"),
    ).toHaveTextContent(
      "A recommendation is a proposal; approval and execution are separate.",
    );
    expect(screen.queryByText(/0\.[0-9]+ confidence/)).not.toBeInTheDocument();
  });

  it("shows abstention separately from missing transport data", () => {
    const abstained: InvestigationAssessmentView = {
      ...assessment,
      confidence: "INSUFFICIENT",
      supportingEvidence: [],
      counterEvidence: [],
      recommendation: null,
    };
    render(<RootCauseAssessmentView assessment={abstained} />);

    expect(screen.getByRole("status")).toHaveTextContent(
      "Insufficient evidence to establish a primary root cause.",
    );
    expect(screen.getByLabelText("Missing evidence")).toHaveTextContent(
      "Tool inspection",
    );
    expect(
      screen.queryByText("Assessment unavailable"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText(
        "Tool wear may have contributed to the dimensional drift.",
      ),
    ).not.toBeInTheDocument();
  });

  it("opens evidence by its canonical reference", () => {
    const onOpenEvidence = vi.fn();
    render(
      <RootCauseAssessmentView
        assessment={assessment}
        onOpenEvidence={onOpenEvidence}
      />,
    );

    fireEvent.click(
      screen.getAllByRole("button", { name: /Open source record/ })[0]!,
    );
    expect(onOpenEvidence).toHaveBeenCalledWith("telemetry:TEL-44");
  });

  it("presents conflicting evidence separately and keeps references navigable", () => {
    const onOpenEvidence = vi.fn();
    render(
      <RootCauseAssessmentView
        assessment={assessment}
        onOpenEvidence={onOpenEvidence}
      />,
    );

    const panel = screen.getByLabelText("Conflicting evidence");
    expect(panel).toHaveTextContent("CONFLICT-1");
    expect(panel).toHaveTextContent(
      "Telemetry indicates drift while the intermediate measurement remains within tolerance.",
    );
    fireEvent.click(
      screen.getByRole("button", {
        name: /Open source record metrology:MEAS-81/,
      }),
    );
    expect(onOpenEvidence).toHaveBeenCalledWith("metrology:MEAS-81");
  });
});
