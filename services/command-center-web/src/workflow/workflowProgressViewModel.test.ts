import { describe, expect, it } from "vitest";

import type {
  IncidentTimelineEvent,
  IncidentTimelineRecord,
} from "../investigation/timelineClient";
import {
  DIGEST,
  event,
  outcome,
  record,
  timeline,
  type Raw,
} from "../test/workflowFixtures";
import {
  classifyOutcome,
  toWorkflowProgressView,
  WorkflowBindingError,
  type OutcomeKind,
} from "./workflowProgressViewModel";

const expected = { worldId: "W-1", actionId: "act-1", commandDigest: DIGEST };

function without(source: Raw, key: string): Raw {
  const { [key]: _removed, ...rest } = source;
  void _removed;
  return rest;
}

describe("classifyOutcome", () => {
  it("treats a missing outcome as absent and unverified", () => {
    for (const raw of [null, undefined]) {
      const view = classifyOutcome(raw, expected);
      expect(view).toMatchObject({ kind: "ABSENT", verified: false });
    }
  });

  it("verifies only a contract-valid VERIFIED_SUCCESS bound to its record", () => {
    const view = classifyOutcome(outcome("VERIFIED_SUCCESS"), expected);
    expect(view).toMatchObject({
      kind: "VERIFIED_SUCCESS",
      verified: true,
      terminal: true,
      coreEventId: "evt-0001",
      twinStatus: "VERIFIED",
      attempts: 1,
      reasons: [],
    });
  });

  it("keeps ACCEPTED distinct from a verified effect", () => {
    const view = classifyOutcome(outcome("ACCEPTED"), expected);
    expect(view.kind).toBe("ACCEPTED");
    expect(view.verified).toBe(false);
    expect(view.terminal).toBe(false);
    expect(view.label).toMatch(/not verified/i);
    expect(view.explanation).toMatch(/not a verified effect/i);
  });

  it("shows UNKNOWN_VERIFY_REQUIRED as uncertainty needing verification", () => {
    const view = classifyOutcome(outcome("UNKNOWN_VERIFY_REQUIRED"), expected);
    expect(view).toMatchObject({
      kind: "UNKNOWN_VERIFY_REQUIRED",
      verified: false,
      reasons: ["CORE_EFFECT_NOT_FOUND"],
    });
    expect(view.label).toMatch(/verification required/i);
    expect(view.explanation).toMatch(/not a success/i);
  });

  it.each(["REJECTED", "FAILED_KNOWN", "CANCELED_BEFORE_EFFECT"] as const)(
    "reads a valid %s as terminal and unverified",
    (state) => {
      const view = classifyOutcome(outcome(state), expected);
      expect(view).toMatchObject({ kind: state, verified: false });
      expect(view.terminal).toBe(true);
    },
  );

  it.each([
    ["an unknown state", outcome("SUCCEEDED")],
    ["a lower-case state", outcome("verified_success")],
    [
      "another contract version",
      outcome("VERIFIED_SUCCESS", {
        contract_version: "automation.outcome.v2",
      }),
    ],
  ])("does not recognise %s", (_name, raw) => {
    expect(classifyOutcome(raw, expected)).toMatchObject({
      kind: "UNSUPPORTED",
      verified: false,
    });
  });

  it.each([
    ["a string", "VERIFIED_SUCCESS"],
    ["an array", [outcome("VERIFIED_SUCCESS")]],
    ["a number", 1],
    ["a missing field", without(outcome("VERIFIED_SUCCESS"), "attempts")],
    ["an extra field", outcome("VERIFIED_SUCCESS", { note: "ok" })],
    [
      "a non-text version",
      outcome("VERIFIED_SUCCESS", { contract_version: 1 }),
    ],
    ["a non-text state", outcome("VERIFIED_SUCCESS", { state: 1 })],
    ["a text terminal flag", outcome("VERIFIED_SUCCESS", { terminal: "true" })],
    [
      "a text verified flag",
      outcome("VERIFIED_SUCCESS", { effect_verified: "true" }),
    ],
    ["a negative attempt count", outcome("VERIFIED_SUCCESS", { attempts: -1 })],
    [
      "a fractional attempt count",
      outcome("VERIFIED_SUCCESS", { attempts: 1.5 }),
    ],
    ["a non-array reasons", outcome("VERIFIED_SUCCESS", { reasons: "" })],
    [
      "a lower-case reason",
      outcome("UNKNOWN_VERIFY_REQUIRED", { reasons: ["why"] }),
    ],
    [
      "a repeated reason",
      outcome("UNKNOWN_VERIFY_REQUIRED", { reasons: ["A", "A"] }),
    ],
    [
      "a malformed digest",
      outcome("VERIFIED_SUCCESS", { command_digest: "sha256:abc" }),
    ],
    ["a blank action id", outcome("VERIFIED_SUCCESS", { action_id: " " })],
    [
      "an unknown core outcome",
      outcome("VERIFIED_SUCCESS", { core_outcome: "DONE" }),
    ],
    [
      "a blank core event id",
      outcome("VERIFIED_SUCCESS", { core_event_id: "" }),
    ],
  ])("treats %s as malformed and unverified", (_name, raw) => {
    expect(classifyOutcome(raw, expected)).toMatchObject({
      kind: "MALFORMED",
      verified: false,
    });
  });

  it.each([
    [
      "verified without the effect flag",
      outcome("VERIFIED_SUCCESS", { effect_verified: false }),
    ],
    [
      "verified but not terminal",
      outcome("VERIFIED_SUCCESS", { terminal: false }),
    ],
    [
      "verified with reasons",
      outcome("VERIFIED_SUCCESS", { reasons: ["LATE"] }),
    ],
    [
      "verified without a core event",
      outcome("VERIFIED_SUCCESS", { core_event_id: null }),
    ],
    [
      "verified without a verified twin",
      outcome("VERIFIED_SUCCESS", { twin_status: "STALE" }),
    ],
    [
      "accepted claiming a verified effect",
      outcome("ACCEPTED", { effect_verified: true }),
    ],
    ["accepted but terminal", outcome("ACCEPTED", { terminal: true })],
    ["accepted with reasons", outcome("ACCEPTED", { reasons: ["X"] })],
    [
      "accepted without Core acceptance",
      outcome("ACCEPTED", { core_outcome: "UNRESOLVED" }),
    ],
    [
      "unknown claiming a verified effect",
      outcome("UNKNOWN_VERIFY_REQUIRED", { effect_verified: true }),
    ],
    [
      "unknown without reasons",
      outcome("UNKNOWN_VERIFY_REQUIRED", { reasons: [] }),
    ],
    [
      "unknown but not terminal",
      outcome("UNKNOWN_VERIFY_REQUIRED", { terminal: false }),
    ],
    [
      "rejected without a Core rejection",
      outcome("REJECTED", { core_outcome: "ACCEPTED" }),
    ],
    ["another action", outcome("VERIFIED_SUCCESS", { action_id: "act-2" })],
    ["another world", outcome("VERIFIED_SUCCESS", { world_id: "W-2" })],
    [
      "another command",
      outcome("VERIFIED_SUCCESS", {
        command_digest: `sha256:${"b".repeat(64)}`,
      }),
    ],
  ])("treats %s as contradictory and unverified", (_name, raw) => {
    expect(classifyOutcome(raw, expected)).toMatchObject({
      kind: "CONTRADICTORY",
      verified: false,
    });
  });

  it("never reports a verified effect for anything but the one valid shape", () => {
    const states = [
      "ACCEPTED",
      "UNKNOWN_VERIFY_REQUIRED",
      "REJECTED",
      "FAILED_KNOWN",
      "CANCELED_BEFORE_EFFECT",
    ];
    const flagged = states.map((state) =>
      classifyOutcome(outcome(state, { effect_verified: true }), expected),
    );
    const kinds = new Set<OutcomeKind>(flagged.map((view) => view.kind));
    expect(flagged.every((view) => !view.verified)).toBe(true);
    expect(kinds).toEqual(new Set<OutcomeKind>(["CONTRADICTORY"]));
  });
});

const lookup = { worldId: "W-1", correlationId: "C-1" };

describe("toWorkflowProgressView", () => {
  it("groups events and the record of each run in the order received", () => {
    const view = toWorkflowProgressView(
      timeline(
        [
          event(1),
          event(1, {
            run_id: "run-2",
            workflow_id: "wf-2",
            action_id: "act-2",
          }),
          event(2),
        ],
        [
          record(),
          record({
            workflow_id: "wf-2",
            run_id: "run-2",
            action_id: "act-2",
            outcome: outcome("ACCEPTED", { action_id: "act-2" }),
          }),
        ],
      ),
      lookup,
    );
    expect(view.runs.map((run) => run.runId)).toEqual(["run-1", "run-2"]);
    const [first, second] = view.runs;
    expect(first?.events.map((item) => item.sequence)).toEqual([1, 2]);
    expect(first).toMatchObject({
      latestState: "COMPLETED",
      latestWaitReason: null,
      verified: true,
      issues: [],
    });
    expect(second).toMatchObject({
      latestState: "WAITING_FOR_APPROVAL",
      latestWaitReason: "APPROVAL",
      verified: false,
    });
    expect(second?.outcome.kind).toBe("ACCEPTED");
    expect(view).toMatchObject({ verifiedRuns: 1, empty: false });
  });

  it("is empty only when there is no event and no record", () => {
    expect(toWorkflowProgressView(timeline([], []), lookup)).toMatchObject({
      empty: true,
      runs: [],
      verifiedRuns: 0,
    });
    expect(
      toWorkflowProgressView(timeline([], [record({ outcome: null })]), lookup),
    ).toMatchObject({ empty: false });
  });

  it.each([
    ["world", { world_id: "W-9" }],
    ["correlation", { correlation_id: "C-9" }],
  ])("rejects a timeline bound to another %s", (_name, meta) => {
    expect(() =>
      toWorkflowProgressView(timeline([event(1)], [record()], meta), lookup),
    ).toThrow(WorkflowBindingError);
  });

  it("keeps a run with events but no record unverified and says so", () => {
    const [run] = toWorkflowProgressView(timeline([event(1)], []), lookup).runs;
    expect(run?.outcome.kind).toBe("ABSENT");
    expect(run?.verified).toBe(false);
    expect(run?.issues).toContain("No action record is linked to this run.");
  });

  it("shows a record with no events and keeps its outcome as read", () => {
    const [run] = toWorkflowProgressView(timeline([], [record()]), lookup).runs;
    expect(run?.events).toEqual([]);
    expect(run?.latestState).toBeNull();
    expect(run?.outcome.kind).toBe("VERIFIED_SUCCESS");
    expect(run?.verified).toBe(true);
  });

  it("does not let a verified claim stand against a contradicting history", () => {
    const cases: [string, IncidentTimelineEvent[], IncidentTimelineRecord[]][] =
      [
        ["actions", [event(1), event(2, { action_id: "act-2" })], [record()]],
        ["duplicate sequence", [event(1), event(1)], [record()]],
        ["two records", [event(1)], [record(), record()]],
        [
          "event action vs record",
          [event(1)],
          [
            record({
              action_id: "act-2",
              outcome: outcome("VERIFIED_SUCCESS", { action_id: "act-2" }),
            }),
          ],
        ],
      ];
    for (const [name, events, records] of cases) {
      const view = toWorkflowProgressView(timeline(events, records), lookup);
      const [run] = view.runs;
      expect(run?.issues.length, name).toBeGreaterThan(0);
      expect(run?.verified, name).toBe(false);
      expect(run?.outcome.kind, name).not.toBe("VERIFIED_SUCCESS");
      expect(view.verifiedRuns, name).toBe(0);
    }
  });

  it("binds each outcome to its own record, not to the lookup alone", () => {
    const view = toWorkflowProgressView(
      timeline(
        [event(1)],
        [record({ command_digest: `sha256:${"d".repeat(64)}` })],
      ),
      lookup,
    );
    expect(view.runs[0]?.outcome.kind).toBe("CONTRADICTORY");
    expect(view.runs[0]?.verified).toBe(false);
  });
});

describe("event order of a run", () => {
  // The BFF sorts the combined events by timestamp, so a run's last response item
  // need not be its highest sequence.
  const first = (changes = {}) =>
    event(1, {
      occurred_at: "2026-12-24T10:00:05Z",
      state: "WAITING_FOR_APPROVAL",
      wait_reason: "APPROVAL",
      ...changes,
    });
  const second = (changes = {}) =>
    event(2, {
      occurred_at: "2026-12-24T10:00:01Z",
      state: "COMPLETED",
      wait_reason: null,
      ...changes,
    });

  it("reads latest state and wait reason from the highest sequence, not the last item", () => {
    // Response order (by timestamp): sequence 2, then sequence 1.
    const [run] = toWorkflowProgressView(
      timeline([second(), first()], [record()]),
      lookup,
    ).runs;
    expect(run?.events.map((item) => item.sequence)).toEqual([1, 2]);
    expect(run?.latestState).toBe("COMPLETED");
    expect(run?.latestWaitReason).toBeNull();
    expect(run?.sequence).toBe("COMPLETE");
    // Timestamps are not part of any contract with the sequence: the exactly bound
    // outcome stays verified.
    expect(run?.issues).toEqual([]);
    expect(run?.verified).toBe(true);
    expect(run?.outcome.kind).toBe("VERIFIED_SUCCESS");
  });

  it.each([
    ["equal", "2026-12-24T10:00:03Z", "2026-12-24T10:00:03Z"],
    ["decreasing", "2026-12-24T10:00:09Z", "2026-12-24T10:00:02Z"],
    ["increasing", "2026-12-24T10:00:02Z", "2026-12-24T10:00:09Z"],
  ])(
    "does not judge an outcome by %s event timestamps",
    (_name, atFirst, atSecond) => {
      const view = toWorkflowProgressView(
        timeline(
          [
            event(1, { occurred_at: atFirst }),
            event(2, { occurred_at: atSecond }),
          ],
          [record()],
        ),
        lookup,
      );
      const [run] = view.runs;
      expect(run?.latestState).toBe("COMPLETED");
      expect(run?.issues).toEqual([]);
      expect(run?.verified).toBe(true);
      expect(view.verifiedRuns).toBe(1);
    },
  );

  it("does not trust response order even when the timestamps agree with sequence", () => {
    const early = event(1, { occurred_at: "2026-12-24T10:00:01Z" });
    const late = event(2, {
      occurred_at: "2026-12-24T10:00:05Z",
      state: "COMPLETED",
    });
    const [run] = toWorkflowProgressView(
      timeline([late, early], [record()]),
      lookup,
    ).runs;
    expect(run?.events.map((item) => item.sequence)).toEqual([1, 2]);
    expect(run?.latestState).toBe("COMPLETED");
    expect(run?.issues).toEqual([]);
    expect(run?.verified).toBe(true);
  });

  it("orders each run on its own sequence when runs interleave", () => {
    const other = (sequence: number, state: string) =>
      event(sequence, {
        workflow_id: "wf-2",
        run_id: "run-2",
        action_id: "act-2",
        state,
        occurred_at: `2026-12-24T10:00:0${sequence + 2}Z`,
      });
    const view = toWorkflowProgressView(
      timeline(
        [event(1), other(1, "A"), event(2), other(2, "B")],
        [
          record(),
          record({
            workflow_id: "wf-2",
            run_id: "run-2",
            action_id: "act-2",
            outcome: null,
          }),
        ],
      ),
      lookup,
    );
    expect(view.runs.map((run) => run.latestState)).toEqual(["COMPLETED", "B"]);
  });

  it("claims no latest state when sequence numbers repeat", () => {
    const [run] = toWorkflowProgressView(
      timeline([event(1), event(1, { state: "OTHER" })], [record()]),
      lookup,
    ).runs;
    expect(run?.sequence).toBe("REPEATED");
    expect(run?.latestState).toBeNull();
    expect(run?.latestWaitReason).toBeNull();
    expect(run?.events).toHaveLength(2);
    expect(run?.verified).toBe(false);
    expect(run?.issues.join(" ")).toMatch(
      /order of this run is not established/,
    );
  });

  it.each([
    ["a gap inside the run", [1, 3]],
    ["a run that does not start at 1", [2, 3]],
    ["a run that starts at 2 alone", [2]],
    ["a late gap", [1, 2, 4]],
  ])(
    "withholds latest state and any verified claim for %s",
    (_name, numbers) => {
      const events = numbers.map((n) => event(n, { state: `STATE_${n}` }));
      const view = toWorkflowProgressView(
        timeline([...events].reverse(), [record()]),
        lookup,
      );
      const [run] = view.runs;
      expect(run?.sequence).toBe("INCOMPLETE");
      // The events that were received are still listed, in sequence order.
      expect(run?.events.map((item) => item.sequence)).toEqual(numbers);
      expect(run?.latestState).toBeNull();
      expect(run?.latestWaitReason).toBeNull();
      expect(run?.issues.join(" ")).toMatch(/not contiguous from 1/);
      expect(run?.verified).toBe(false);
      expect(run?.outcome.kind).toBe("CONTRADICTORY");
      expect(view.verifiedRuns).toBe(0);
    },
  );

  it("keeps a run with no events complete, with nothing to claim", () => {
    const [run] = toWorkflowProgressView(timeline([], [record()]), lookup).runs;
    expect(run?.sequence).toBe("COMPLETE");
    expect(run?.latestState).toBeNull();
    expect(run?.verified).toBe(true);
  });

  it("shows an unreadable timestamp as data quality, not as a contradiction", () => {
    const [run] = toWorkflowProgressView(
      timeline([event(1, { occurred_at: "not a time" }), event(2)], [record()]),
      lookup,
    ).runs;
    expect(run?.events.map((item) => item.timeReadable)).toEqual([false, true]);
    expect(run?.issues).toEqual([]);
    expect(run?.latestState).toBe("COMPLETED");
    expect(run?.verified).toBe(true);
  });
});
