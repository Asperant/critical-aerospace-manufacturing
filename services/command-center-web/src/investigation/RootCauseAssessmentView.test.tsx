import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { RootCauseAssessmentView } from "./RootCauseAssessmentView";
import { toInvestigationAssessmentView } from "./investigationViewModel";

const binding = {
  agentRunId: "agent-run-17",
  runId: "run-17",
  branchId: "branch-main",
};
const output = {
  contract_version: "ai.root-cause-assessment.v1",
  assessment_id: "00000000-0000-4000-8000-000000000017",
  incident_id: "INC-17",
  world_id: "WORLD-7",
  base_revision: "twin-r42",
  evidence_set_sha256: "a".repeat(64),
  status: "ASSESSMENT_READY",
  hypotheses: [
    {
      hypothesis_id: "HYP-1",
      rank: 1,
      statement: "Tool wear may have contributed to the dimensional drift.",
      supporting_evidence_ids: ["E-1"],
      counter_evidence_ids: ["E-2"],
      confidence_context: "MODERATE",
      alternatives: ["Fixture movement may also explain the drift."],
    },
  ],
  evidence: [
    {
      evidence_id: "E-1",
      source_type: "TELEMETRY_SUMMARY",
      source_reference: "telemetry:TEL-44",
      source_revision: "telemetry-run-44",
      world_id: "WORLD-7",
      observed_at: "2026-12-08T10:00:00Z",
      summary: "Vibration rose during the preceding operation.",
    },
    {
      evidence_id: "E-2",
      source_type: "CORE_FACT",
      source_reference: "metrology:MEAS-81",
      source_revision: "inspection-record-81",
      world_id: "WORLD-7",
      observed_at: "2026-12-08T10:10:00Z",
      summary: "The prior measurement was within tolerance.",
    },
  ],
  evidence_gaps: [
    {
      source_type: "VISION_OBSERVATION",
      status: "MISSING",
      reason: "Inspection is not available.",
    },
  ],
  conflicts: [
    {
      conflict_id: "CONFLICT-1",
      evidence_ids: ["E-1", "E-2"],
      description:
        "Telemetry indicates drift while metrology remains within tolerance.",
    },
  ],
  created_at: "2026-12-08T11:00:00Z",
};

describe("RootCauseAssessmentView", () => {
  it(
    "renders canonical hypotheses, provenance, abstention and conflict references",
    () => {
      const assessment = toInvestigationAssessmentView(output, binding);
      expect(assessment).not.toBeNull();
      render(<RootCauseAssessmentView assessment={assessment!} />);

      expect(screen.getAllByText("MODERATE").length).toBeGreaterThan(0);
      expect(
        screen.getByText(output.hypotheses[0]!.statement),
      ).toBeInTheDocument();
      expect(screen.getByLabelText("Counter-evidence")).toHaveTextContent(
        "The prior measurement was within tolerance.",
      );
      expect(screen.getByLabelText("Conflicting evidence")).toHaveTextContent(
        "CONFLICT-1",
      );
      expect(screen.getByLabelText("Missing evidence")).toHaveTextContent(
        "Inspection is not available.",
      );
      expect(
        screen.queryByLabelText("Operational recommendation"),
      ).not.toBeInTheDocument();
    },
  );

  it("opens source evidence by the canonical source reference", () => {
    const onOpenEvidence = vi.fn();
    const assessment = toInvestigationAssessmentView(output, binding);
    render(
      <RootCauseAssessmentView
        assessment={assessment!}
        onOpenEvidence={onOpenEvidence}
      />,
    );
    fireEvent.click(
      screen.getAllByRole("button", { name: /Open source record/ })[0]!,
    );
    expect(onOpenEvidence).toHaveBeenCalledWith("telemetry:TEL-44");
  });

  it("displays the canonical abstention without inventing a hypothesis", () => {
    const assessment = toInvestigationAssessmentView(
      {
        ...output,
        status: "INSUFFICIENT_EVIDENCE",
        hypotheses: [],
        evidence: [],
        conflicts: [],
      },
      binding,
    );
    expect(assessment).not.toBeNull();
    render(<RootCauseAssessmentView assessment={assessment!} />);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Insufficient evidence to establish a primary root cause.",
    );
    expect(
      screen.queryByText(output.hypotheses[0]!.statement),
    ).not.toBeInTheDocument();
  });

  it(
    "rejects generic output, cross-world evidence, and dangling evidence references",
    () => {
      expect(
        toInvestigationAssessmentView(
          {
            contract_version: "ai.signal-triage.v1",
            incident_id: "INC-17",
          },
          binding,
        ),
      ).toBeNull();
      expect(
        toInvestigationAssessmentView(
          {
            ...output,
            evidence: output.evidence.map((item, index) =>
              index === 0 ? { ...item, world_id: "WORLD-OTHER" } : item,
            ),
          },
          binding,
        ),
      ).toBeNull();
      expect(
        toInvestigationAssessmentView(
          {
            ...output,
            hypotheses: [
              {
                ...output.hypotheses[0]!,
                supporting_evidence_ids: ["missing"],
              },
            ],
          },
          binding,
        ),
      ).toBeNull();
    },
  );
});
