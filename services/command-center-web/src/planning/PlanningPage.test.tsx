import { act, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { RecoveryPlan } from "../contract/recoveryPlan.generated";
import {
  contractRecoveryPlan,
  contractSelfReportedPlan,
} from "../test/planFixtures";
import { PlanningPage } from "./PlanningPage";
import {
  buildPlanReview,
  isExpired,
  type IndependentReportView,
} from "./planReviewViewModel";

const NOW = new Date("2026-10-27T08:02:00Z");

function reportFor(
  plan: RecoveryPlan,
  overrides: Partial<IndependentReportView> = {},
): IndependentReportView {
  return {
    status: "VALID",
    validatorId: "schedule-validator",
    validatorVersion: "1",
    checkedAt: "2026-10-27T08:01:30Z",
    planId: plan.recovery_plan_id,
    planContentDigest: plan.content_digest,
    worldId: plan.world_id,
    snapshotRevision: plan.source_snapshot.snapshot_revision,
    planViolations: [],
    candidates: plan.candidate_schedules.map((c) => ({
      candidateId: c.candidate_id,
      status: "VALID",
      violations: [],
    })),
    unverified: [],
    ...overrides,
  };
}

const verdicts = (plan: RecoveryPlan, report: IndependentReportView | null) =>
  buildPlanReview(plan, report, false).candidates.map((c) => c.verdict);

const FOUND = { scope: "BINDING", code: "WORLD_MISMATCH", subject: null };

describe("plan review projection", () => {
  const plan = contractRecoveryPlan();

  it.each<[string, Partial<IndependentReportView>, string[]]>([
    ["complete and clean", {}, ["VALID", "VALID"]],
    [
      "unverified constraints",
      { status: "INCOMPLETE", unverified: ["ACTIVE_HOLDS"] },
      ["INCOMPLETE", "INCOMPLETE"],
    ],
    [
      "a plan-level violation",
      { planViolations: [FOUND] },
      ["INVALID", "INVALID"],
    ],
    [
      "a rejected report with no candidates",
      { planViolations: [FOUND], candidates: [] },
      ["INVALID", "INVALID"],
    ],
    [
      "a missing candidate",
      { candidates: [] },
      ["NOT_VALIDATED", "NOT_VALIDATED"],
    ],
    [
      "candidate violations or an invalid status",
      {
        candidates: [
          {
            candidateId: "FIXTURE-CAND-A",
            status: "VALID",
            violations: [FOUND],
          },
          {
            candidateId: "FIXTURE-CAND-B",
            status: "INVALID",
            violations: [],
          },
        ],
      },
      ["INVALID", "INVALID"],
    ],
    [
      "a candidate reported twice",
      {
        candidates: ["VALID", "VALID"].map(() => ({
          candidateId: "FIXTURE-CAND-A",
          status: "VALID" as const,
          violations: [],
        })),
      },
      ["NOT_VALIDATED", "NOT_VALIDATED"],
    ],
    [
      "an incomplete candidate with nothing listed as unverified",
      {
        candidates: [
          {
            candidateId: "FIXTURE-CAND-A",
            status: "INCOMPLETE",
            violations: [],
          },
        ],
      },
      ["INCOMPLETE", "NOT_VALIDATED"],
    ],
    [
      "an invalid report that gives no reason",
      { status: "INVALID" },
      ["INVALID", "INVALID"],
    ],
    [
      "something unverified in a report that calls itself VALID",
      { unverified: ["ACTIVE_HOLDS"] },
      ["INCOMPLETE", "INCOMPLETE"],
    ],
    [
      "VALID candidates inside an INCOMPLETE report",
      { status: "INCOMPLETE" },
      ["INCOMPLETE", "INCOMPLETE"],
    ],
    [
      "a clean candidate beside the one that made the report INVALID",
      {
        status: "INVALID",
        candidates: [
          { candidateId: "FIXTURE-CAND-A", status: "VALID", violations: [] },
          {
            candidateId: "FIXTURE-CAND-B",
            status: "INVALID",
            violations: [FOUND],
          },
        ],
      },
      ["VALID", "INVALID"],
    ],
  ])("judges %s", (_name, overrides, expected) => {
    expect(verdicts(plan, reportFor(plan, overrides))).toEqual(expected);
  });

  it.each<keyof IndependentReportView>([
    "planId",
    "planContentDigest",
    "worldId",
    "snapshotRevision",
  ])("does not apply a report whose %s differs or is missing", (field) => {
    for (const value of ["other", null]) {
      const report = reportFor(plan, { [field]: value });
      expect(buildPlanReview(plan, report, false).binding).toBe("NOT_BOUND");
      expect(verdicts(plan, report)).toEqual([
        "NOT_VALIDATED",
        "NOT_VALIDATED",
      ]);
    }
  });

  it("never turns a producer's own claim into a verdict", () => {
    const claimed = contractSelfReportedPlan();
    expect(
      claimed.candidate_schedules.some(
        (c) => c.validation_result.status === "REPORTED_VALID",
      ),
    ).toBe(true);
    expect(new Set(verdicts(claimed, null))).toEqual(
      new Set(["NOT_VALIDATED"]),
    );
  });

  it("expires at valid_until and on an unreadable expiry", () => {
    const expired = (validUntil: string, at: string) =>
      isExpired(validUntil, Date.parse(at));
    expect(expired(plan.valid_until, "2026-10-27T08:04:59Z")).toBe(false);
    expect(expired(plan.valid_until, plan.valid_until)).toBe(true);
    expect(expired("soon", plan.generated_at)).toBe(true);
  });

  it("shows computed values and ranking as the producer gave them", () => {
    const [first, second] = plan.candidate_schedules;
    const computed: RecoveryPlan = {
      ...plan,
      comparison: {
        status: "COMPUTED",
        ranking: [second!.candidate_id, first!.candidate_id],
      },
      candidate_schedules: [
        {
          ...first!,
          predicted_objectives: [
            // Same unit, different metric: must not be shown as tardiness.
            {
              metric: "makespan",
              unit: "minute",
              status: "COMPUTED",
              value: 99,
            },
            {
              metric: "total_tardiness",
              unit: "minute",
              status: "COMPUTED",
              value: 0,
            },
          ],
        },
        second!,
      ],
    };
    const review = buildPlanReview(computed, null, false);
    expect(review.candidates.map((c) => c.rank)).toEqual([2, 1]);
    expect(review.candidates.map((c) => c.objectiveValues)).toEqual([
      [0, null],
      [null, null],
    ]);
  });
});

describe("planning page", () => {
  const plan = contractRecoveryPlan();

  it("says plan data is unavailable instead of showing a verdict", () => {
    render(<PlanningPage plan={null} />);
    expect(
      screen.getByRole("heading", { name: "No recovery plan available" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("presents the fixture honestly when nothing has been computed", () => {
    render(<PlanningPage plan={plan} now={NOW} />);
    expect(
      screen.getByText("Development fixture — not operational output."),
    ).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "No independent validation report is available",
    );
    const table = within(
      screen.getByRole("region", { name: "Candidate comparison table" }),
    );
    expect(table.getAllByText("NOT VALIDATED")).toHaveLength(2);
    expect(table.getAllByText("Not ranked")).toHaveLength(2);
    expect(table.getAllByText("Producer recommended")).toHaveLength(1);
    // Two objective terms and moved assignments, for two candidates.
    expect(table.getAllByText("Not computed")).toHaveLength(6);
    expect(screen.getByText("No rationale is available.")).toBeInTheDocument();
  });

  it("states what was not verified and never colours a producer claim", () => {
    const claimed = contractSelfReportedPlan();
    render(
      <PlanningPage
        plan={claimed}
        report={reportFor(claimed, {
          status: "INCOMPLETE",
          unverified: ["ACTIVE_HOLDS"],
        })}
        now={NOW}
      />,
    );
    expect(screen.getByText("ACTIVE_HOLDS")).toBeInTheDocument();
    expect(
      screen.getAllByText("INCOMPLETE — not proven feasible").length,
    ).toBeGreaterThan(0);
    for (const claim of screen.getAllByText(
      "Producer claims valid (unattested)",
    ))
      expect(claim.closest(".status-good")).toBeNull();
    expect(document.querySelector(".status-good")).toBeNull();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("flags an expired plan and an unmatched report", () => {
    render(
      <PlanningPage
        plan={plan}
        report={reportFor(plan, { planId: "other" })}
        now={new Date("2026-10-27T09:00:00Z")}
      />,
    );
    const alerts = screen.getAllByRole("alert").map((a) => a.textContent);
    expect(alerts[0]).toContain("expired");
    expect(alerts[1]).toContain("does not match this exact plan");
    expect(screen.queryByText("VALID")).not.toBeInTheDocument();
  });

  it("shows a clean verdict as current only until the plan expires", () => {
    const view = (now: Date) => (
      <PlanningPage plan={plan} report={reportFor(plan)} now={now} />
    );
    const { rerender } = render(view(NOW));
    expect(screen.getAllByText("VALID")[0]).toHaveClass("status-good");
    rerender(view(new Date(plan.valid_until)));
    expect(screen.queryByText("VALID")).not.toBeInTheDocument();
    expect(document.querySelector(".status-good")).toBeNull();
    expect(
      screen.getAllByText("VALID when checked — plan expired").length,
    ).toBeGreaterThan(0);
  });

  it("handles a failed solve with no assignments", () => {
    const [first] = plan.candidate_schedules;
    render(
      <PlanningPage
        plan={{
          ...plan,
          candidate_schedules: [
            {
              ...first!,
              assignments: [],
              solve: { status: "INFEASIBLE", wall_time_ms: 12 },
            },
          ],
        }}
        now={NOW}
      />,
    );
    expect(screen.getByText("INFEASIBLE")).toHaveClass("status-critical");
    expect(
      screen.getByText("This candidate has no assignments."),
    ).toBeInTheDocument();
  });
});

describe("live expiry", () => {
  const plan = contractRecoveryPlan();
  const untilExpiry = Date.parse(plan.valid_until) - NOW.getTime();
  const later = { ...plan, valid_until: "2026-10-27T08:10:00Z" };
  const tick = (ms: number) => act(() => vi.advanceTimersByTime(ms));
  const page = (shown: RecoveryPlan) => (
    <PlanningPage plan={shown} report={reportFor(shown)} />
  );
  const current = () => screen.queryAllByText("VALID").length > 0;

  function mount(shown: RecoveryPlan) {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    return render(page(shown));
  }

  afterEach(() => {
    vi.useRealTimers();
  });

  it("withdraws a current VALID at valid_until while left open", () => {
    mount(plan);
    tick(untilExpiry - 1);
    expect(current()).toBe(true);
    tick(1);
    expect(current()).toBe(false);
    expect(document.querySelector(".status-good")).toBeNull();
    expect(screen.getByRole("alert")).toHaveTextContent("expired");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("follows a replaced plan and stops its timer on unmount", () => {
    const view = mount(plan);
    view.rerender(page(later));
    tick(untilExpiry);
    expect(current()).toBe(true);
    // Replaced by a plan that is already past its expiry.
    view.rerender(page(plan));
    expect(current()).toBe(false);
    view.rerender(page(later));
    expect(vi.getTimerCount()).toBe(1);
    view.unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("notices a wall clock that jumped past the expiry", () => {
    mount(later);
    vi.setSystemTime(new Date(later.valid_until));
    tick(1000);
    expect(current()).toBe(false);
  });

  it("starts no timer when the clock is pinned", () => {
    vi.useFakeTimers();
    // The wall clock is before expiry, so only the pin can stop a timer.
    vi.setSystemTime(NOW);
    render(<PlanningPage plan={plan} now={NOW} />);
    expect(vi.getTimerCount()).toBe(0);
  });
});
