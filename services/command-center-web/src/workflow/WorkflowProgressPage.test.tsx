import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { SessionProvider } from "../session/SessionProvider";
import { envelope, FakeBff, jsonResponse } from "../test/fakeBff";
import { contractFacilityState } from "../test/fixtures";
import { event, outcome, record, timeline } from "../test/workflowFixtures";
import type { IncidentTimeline } from "../investigation/timelineClient";

const LOOKUP = "/workflow-progress?world_id=W-1&correlation_id=C-1";

interface Seen {
  query: URLSearchParams;
  credentials: RequestCredentials | undefined;
}

/** The fake BFF plus a scripted /v1/incidents/timeline. */
function install(
  answer: (query: URLSearchParams) => Response | Promise<Response>,
) {
  const bff = new FakeBff().install();
  const session = globalThis.fetch;
  const seen: Seen[] = [];
  vi.stubGlobal(
    "fetch",
    async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = new URL(String(input), "https://cc.invalid");
      if (url.pathname !== "/v1/incidents/timeline")
        return session(input, init);
      seen.push({ query: url.searchParams, credentials: init?.credentials });
      return answer(url.searchParams);
    },
  );
  return { bff, seen };
}

async function open(path: string) {
  const view = render(
    <MemoryRouter initialEntries={[path]}>
      <SessionProvider>
        <App />
      </SessionProvider>
    </MemoryRouter>,
  );
  await act(async () => undefined);
  return view;
}

/** The app's topbar; the page heading is also a header element. */
const topbar = () =>
  screen
    .getByRole("navigation", { name: "Primary" })
    .closest("header") as HTMLElement;
const ok = (body: IncidentTimeline) => () => jsonResponse(200, body);
const results = () =>
  screen.getByRole("region", { name: "Workflow progress results" });

describe("workflow progress page", () => {
  it("states that the lookup is by world and correlation and loads nothing", async () => {
    const { seen } = install(ok(timeline([], [])));
    await open("/workflow-progress");
    expect(
      screen.getByRole("heading", { level: 1, name: "Workflow progress" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/not a global workflow list/i)).toBeInTheDocument();
    expect(
      screen.getByText("world_id", { selector: "code" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("correlation_id", { selector: "code" }),
    ).toBeInTheDocument();
    expect(seen).toEqual([]);
    // Read-only: the lookup is the only action on the page.
    const main = screen.getByRole("main");
    expect(
      within(main)
        .getAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual(["Load workflow progress"]);
  });

  it("is reachable from the primary navigation", async () => {
    install(ok(timeline([], [])));
    await open("/overview");
    const nav = screen.getByRole("navigation", { name: "Primary" });
    await act(async () => {
      fireEvent.click(within(nav).getByRole("link", { name: "WORKFLOW" }));
    });
    expect(
      screen.getByRole("heading", { level: 1, name: "Workflow progress" }),
    ).toBeInTheDocument();
    // The existing links are still there, investigation included.
    expect(
      within(nav).getByRole("link", { name: "INVESTIGATION" }),
    ).toBeInTheDocument();
  });

  it("asks for exactly the entered world and correlation, with the session", async () => {
    const { seen } = install(ok(timeline([event(1), event(2)], [record()])));
    await open("/workflow-progress");
    fireEvent.change(screen.getByLabelText("World ID"), {
      target: { value: " W-1 " },
    });
    fireEvent.change(screen.getByLabelText("Correlation ID"), {
      target: { value: "C-1" },
    });
    await act(async () => {
      fireEvent.click(
        screen.getByRole("button", { name: "Load workflow progress" }),
      );
    });
    await waitFor(() => expect(seen).toHaveLength(1));
    expect(Object.fromEntries(seen[0]?.query ?? [])).toEqual({
      world_id: "W-1",
      correlation_id: "C-1",
    });
    expect(seen[0]?.credentials).toBe("include");
    expect(await screen.findByText("Run run-1")).toBeInTheDocument();
  });

  it("shows a verified effect only for a contract-valid verified outcome", async () => {
    install(ok(timeline([event(1), event(2)], [record()])));
    await open(LOOKUP);
    const panel = await within(results()).findByRole("article", {
      name: "Run run-1",
    });
    expect(within(panel).getByText("Effect verified")).toBeInTheDocument();
    expect(within(panel).getByText(/Verified effect/)).toBeInTheDocument();
    expect(within(panel).getByText("evt-0001")).toBeInTheDocument();
    expect(within(panel).getByText("VERIFIED")).toBeInTheDocument();
    expect(
      within(results()).getByText(/1 run · 1 verified/),
    ).toBeInTheDocument();
    // Progress is read from the events, in order.
    const steps = within(
      within(panel).getByRole("list", { name: "Events of run run-1" }),
    ).getAllByRole("listitem");
    expect(steps.map((item) => item.textContent)).toEqual([
      expect.stringContaining("1. WAITING_FOR_APPROVAL"),
      expect.stringContaining("2. COMPLETED"),
    ]);
    expect(within(panel).getByText("apr-1")).toBeInTheDocument();
  });

  it("keeps ACCEPTED visibly different from a verified effect", async () => {
    install(
      ok(timeline([event(1)], [record({ outcome: outcome("ACCEPTED") })])),
    );
    await open(LOOKUP);
    const panel = await screen.findByRole("article", { name: "Run run-1" });
    expect(within(panel).getByText("Effect not verified")).toBeInTheDocument();
    expect(within(panel).queryByText("Effect verified")).toBeNull();
    expect(
      within(panel).getByText(/Accepted, not verified/),
    ).toBeInTheDocument();
    expect(
      within(panel).getByText(/Acceptance is not a verified effect/),
    ).toBeInTheDocument();
    expect(
      within(results()).getByText(/1 run · 0 verified/),
    ).toBeInTheDocument();
  });

  it.each([
    [
      "UNKNOWN_VERIFY_REQUIRED",
      outcome("UNKNOWN_VERIFY_REQUIRED"),
      /Unknown, verification required/,
    ],
    ["no outcome", null, /No outcome recorded/],
    ["an unrecognised state", outcome("SUCCEEDED"), /Outcome not recognised/],
    ["a malformed outcome", { state: "VERIFIED_SUCCESS" }, /Outcome malformed/],
    [
      "a contradictory outcome",
      outcome("VERIFIED_SUCCESS", { effect_verified: false }),
      /Outcome contradictory/,
    ],
    [
      "an outcome for another action",
      outcome("VERIFIED_SUCCESS", { action_id: "act-9" }),
      /Outcome contradictory/,
    ],
  ])("leaves %s unverified", async (_name, raw, label) => {
    install(ok(timeline([event(1)], [record({ outcome: raw })])));
    await open(LOOKUP);
    const panel = await screen.findByRole("article", { name: "Run run-1" });
    expect(within(panel).getByText(label)).toBeInTheDocument();
    expect(within(panel).getByText("Effect not verified")).toBeInTheDocument();
    expect(within(panel).queryByText("Effect verified")).toBeNull();
  });

  it("lists the findings of a run whose history contradicts itself", async () => {
    install(
      ok(timeline([event(1), event(2, { action_id: "act-2" })], [record()])),
    );
    await open(LOOKUP);
    const panel = await screen.findByRole("article", { name: "Run run-1" });
    expect(
      within(
        within(panel).getByRole("list", { name: "Run findings" }),
      ).getByText(/different actions/),
    ).toBeInTheDocument();
    expect(within(panel).getByText("Effect not verified")).toBeInTheDocument();
    expect(
      within(panel).getByText(/Outcome contradictory/),
    ).toBeInTheDocument();
  });

  it("shows progress in sequence order when the response order disagrees", async () => {
    // The BFF orders by timestamp: sequence 2 arrives before sequence 1.
    install(
      ok(
        timeline(
          [
            event(2, {
              occurred_at: "2026-12-24T10:00:01Z",
              state: "COMPLETED",
              wait_reason: null,
            }),
            event(1, {
              occurred_at: "2026-12-24T10:00:05Z",
              state: "WAITING_FOR_APPROVAL",
              wait_reason: "APPROVAL",
            }),
          ],
          [record()],
        ),
      ),
    );
    await open(LOOKUP);
    const panel = await screen.findByRole("article", { name: "Run run-1" });
    const steps = within(
      within(panel).getByRole("list", { name: "Events of run run-1" }),
    ).getAllByRole("listitem");
    expect(steps.map((item) => item.textContent)).toEqual([
      expect.stringContaining("1. WAITING_FOR_APPROVAL"),
      expect.stringContaining("2. COMPLETED"),
    ]);
    expect(
      within(panel).getByText("Latest state").nextElementSibling,
    ).toHaveTextContent("COMPLETED");
    expect(
      within(panel).getByText("Waiting on").nextElementSibling,
    ).toHaveTextContent("Nothing recorded");
    // Timestamps carry no contract with the sequence: no finding, still verified.
    expect(
      within(panel).queryByRole("list", { name: "Run findings" }),
    ).toBeNull();
    expect(within(panel).getByText("Effect verified")).toBeInTheDocument();
  });

  it("withholds the latest state when a sequence number is missing", async () => {
    install(ok(timeline([event(1), event(3, { state: "LATE" })], [record()])));
    await open(LOOKUP);
    const panel = await screen.findByRole("article", { name: "Run run-1" });
    const steps = within(
      within(panel).getByRole("list", { name: "Events of run run-1" }),
    ).getAllByRole("listitem");
    expect(steps.map((item) => item.textContent)).toEqual([
      expect.stringContaining("1. WAITING_FOR_APPROVAL"),
      expect.stringContaining("3. LATE"),
    ]);
    for (const label of ["Latest state", "Waiting on"])
      expect(
        within(panel).getByText(label).nextElementSibling,
      ).toHaveTextContent("Not established (event sequence is incomplete)");
    expect(
      within(
        within(panel).getByRole("list", { name: "Run findings" }),
      ).getByText(/not contiguous from 1/),
    ).toBeInTheDocument();
    expect(within(panel).getByText("Effect not verified")).toBeInTheDocument();
    expect(within(panel).queryByText("Effect verified")).toBeNull();
  });

  it("shows an unreadable timestamp as text without touching the outcome", async () => {
    install(
      ok(
        timeline(
          [event(1, { occurred_at: "not a time" }), event(2)],
          [record()],
        ),
      ),
    );
    await open(LOOKUP);
    const panel = await screen.findByRole("article", { name: "Run run-1" });
    expect(
      within(panel).getByText("not a time (time not readable)"),
    ).toBeInTheDocument();
    expect(within(panel).queryByText("Invalid Date")).toBeNull();
    expect(within(panel).getByText("Effect verified")).toBeInTheDocument();
  });

  it("claims no latest state when the order of a run is not established", async () => {
    install(ok(timeline([event(1), event(1, { state: "OTHER" })], [record()])));
    await open(LOOKUP);
    const panel = await screen.findByRole("article", { name: "Run run-1" });
    for (const label of ["Latest state", "Waiting on"])
      expect(
        within(panel).getByText(label).nextElementSibling,
      ).toHaveTextContent("Not established (event order is inconsistent)");
    expect(within(panel).getByText("Effect not verified")).toBeInTheDocument();
  });

  it("says plainly when nothing is recorded and does not call that verified", async () => {
    install(ok(timeline([], [])));
    await open(LOOKUP);
    const note = await within(results()).findByRole("status");
    expect(note).toHaveTextContent("No workflow history");
    expect(note).toHaveTextContent("not evidence that nothing happened");
    expect(note).toHaveTextContent("no effect is verified");
    expect(screen.queryByRole("article")).toBeNull();
  });

  it.each([
    [
      "an unavailable history source",
      () => jsonResponse(503, envelope("DEPENDENCY_UNAVAILABLE", "down")),
      "A required history source is unavailable.",
    ],
    [
      "another failure status",
      () => jsonResponse(500, envelope("INTERNAL", "boom")),
      "Incident timeline request failed (500).",
    ],
    [
      "a response that is not JSON",
      () => new Response("not json", { status: 200 }),
      "The incident timeline response was not JSON.",
    ],
    [
      "a malformed body",
      () => jsonResponse(200, { contract_version: "bff.incident-timeline.v1" }),
      "does not match the requested binding",
    ],
    [
      "another world",
      () =>
        jsonResponse(
          200,
          timeline([event(1)], [record()], { world_id: "W-2" }),
        ),
      "does not match the requested binding",
    ],
    [
      "another correlation",
      () =>
        jsonResponse(
          200,
          timeline([event(1)], [record()], { correlation_id: "C-2" }),
        ),
      "does not match the requested binding",
    ],
  ])("fails closed on %s", async (_name, answer, message) => {
    install(answer);
    await open(LOOKUP);
    const alert = await within(results()).findByRole("alert");
    expect(alert).toHaveTextContent(message);
    expect(alert).toHaveTextContent("no effect is assumed or verified");
    expect(screen.queryByRole("article")).toBeNull();
    expect(screen.queryByText(/Effect verified/)).toBeNull();
  });

  it("fails closed when the service cannot be reached", async () => {
    install(() => {
      throw new TypeError("network down");
    });
    await open(LOOKUP);
    expect(await within(results()).findByRole("alert")).toHaveTextContent(
      "The incident timeline service could not be reached.",
    );
    expect(screen.queryByRole("article")).toBeNull();
  });

  it("ends the session on 401 and shows nothing", async () => {
    const { bff } = install(() =>
      jsonResponse(401, envelope("UNAUTHORIZED", "Authentication required")),
    );
    await open("/workflow-progress");
    // A settled session, then a lookup the server refuses.
    expect(await within(topbar()).findByText("Session active")).toBeVisible();
    fireEvent.change(screen.getByLabelText("World ID"), {
      target: { value: "W-1" },
    });
    fireEvent.change(screen.getByLabelText("Correlation ID"), {
      target: { value: "C-1" },
    });
    await act(async () => {
      fireEvent.click(
        screen.getByRole("button", { name: "Load workflow progress" }),
      );
    });
    expect(await within(results()).findByRole("alert")).toHaveTextContent(
      "Your session has expired.",
    );
    expect(screen.queryByRole("article")).toBeNull();
    expect(
      await within(topbar()).findByRole("link", { name: "Sign in" }),
    ).toBeInTheDocument();
    expect(within(topbar()).queryByText("Session active")).toBeNull();
    expect(bff.paths()).toContain("GET /v1/session");
  });

  it("does not show an earlier lookup's runs under a new lookup", async () => {
    let release: (response: Response) => void = () => undefined;
    const { seen } = install((query) =>
      query.get("correlation_id") === "C-1"
        ? jsonResponse(200, timeline([event(1)], [record()]))
        : new Promise<Response>((resolve) => {
            release = resolve;
          }),
    );
    await open(LOOKUP);
    expect(await screen.findByText("Run run-1")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Correlation ID"), {
      target: { value: "C-2" },
    });
    await act(async () => {
      fireEvent.click(
        screen.getByRole("button", { name: "Load workflow progress" }),
      );
    });
    expect(
      within(results()).getByText("Loading authenticated workflow history…"),
    ).toBeInTheDocument();
    expect(screen.queryByText("Run run-1")).toBeNull();
    await act(async () => {
      release(jsonResponse(200, timeline([], [], { correlation_id: "C-2" })));
    });
    expect(await within(results()).findByRole("status")).toHaveTextContent(
      "No workflow history",
    );
    expect(seen.map((item) => item.query.get("correlation_id"))).toEqual([
      "C-1",
      "C-2",
    ]);
  });

  it("leaves the investigation page and its timeline link unchanged", async () => {
    install(ok(timeline([event(1)], [record()])));
    await open(LOOKUP);
    const link = await screen.findByRole("link", {
      name: "Open this correlation in the investigation workspace",
    });
    expect(link).toHaveAttribute(
      "href",
      "/investigation?world_id=W-1&correlation_id=C-1",
    );
  });
});

// Synthetic contract fixture, re-scoped to a test world. Not runtime evidence.
function syntheticSnapshot(worldId: string) {
  const state = structuredClone(contractFacilityState());
  state.meta.world.world_id = worldId;
  return state;
}

const snapshot = () =>
  screen.getByRole("region", { name: "Current Twin-backed world snapshot" });

describe("workflow progress world snapshot", () => {
  const history = ok(timeline([event(1), event(2)], [record()]));

  it("reads no facility state without a lookup", async () => {
    const { bff } = install(history);
    await open("/workflow-progress");
    expect(snapshot()).toHaveTextContent("until a lookup is entered");
    expect(bff.paths()).not.toContain("GET /v1/facility-state");
  });

  it("shows the matching world's snapshot with its provenance", async () => {
    const { bff } = install(history);
    bff.withFacilityState(syntheticSnapshot("W-1"));
    await open(LOOKUP);
    const lots = await within(snapshot()).findByRole("table", {
      name: "Snapshot lots",
    });
    expect(lots).toHaveTextContent("LOT-002");
    expect(lots).toHaveTextContent("MATERIAL_HOLD-004");
    expect(lots).toHaveTextContent("ROUTE-B · VISIT-03 · position 2");
    expect(lots).toHaveTextContent("ACTUAL");
    const equipment = within(snapshot()).getByRole("table", {
      name: "Snapshot equipment",
    });
    expect(equipment).toHaveTextContent("PLANNED_MAINTENANCE");
    expect(equipment).toHaveTextContent("OBSERVED");
    for (const value of [
      "state-0042",
      "2026-10-23T09:00:00Z",
      "2026-10-23T09:00:05Z",
      "digital-twin-service",
      "twin-r118",
      "not evidence that any workflow action caused an effect",
    ])
      expect(snapshot()).toHaveTextContent(value);
    const call = bff.calls.find((item) => item.path === "/v1/facility-state");
    expect(call?.query.get("world_id")).toBe("W-1");
  });

  it.each([
    [
      "another world",
      () => jsonResponse(200, syntheticSnapshot("W-2")),
      "does not match the requested world",
    ],
    [
      "an unavailable source",
      () =>
        jsonResponse(
          503,
          envelope("DEPENDENCY_UNAVAILABLE", "down", {
            unavailable_sources: ["digital-twin-service"],
          }),
        ),
      "Unavailable sources: digital-twin-service.",
    ],
    [
      "a malformed body",
      () => jsonResponse(200, { contract_version: "bff.facility-state.v1" }),
      "not a facility-state view",
    ],
    [
      "an unexpected status",
      () => jsonResponse(500, envelope("INTERNAL", "boom")),
      "Unexpected BFF status 500.",
    ],
  ])("fails closed on %s", async (_name, answer, message) => {
    const { bff } = install(history);
    bff.facilityState = answer;
    await open(LOOKUP);
    const alert = await within(snapshot()).findByRole("alert");
    expect(alert).toHaveTextContent(message);
    expect(alert).toHaveTextContent("No world snapshot is shown");
    expect(within(snapshot()).queryByRole("table")).toBeNull();
    // The workflow history is a separate read and is unaffected.
    expect(screen.getByText("Run run-1")).toBeInTheDocument();
  });

  it("states that empty collections are not evidence", async () => {
    const { bff } = install(history);
    const empty = syntheticSnapshot("W-1");
    empty.facility.equipment = [];
    empty.facility.lots = [];
    bff.withFacilityState(empty);
    await open(LOOKUP);
    expect(
      await within(snapshot()).findByText(/lists no equipment/),
    ).toBeInTheDocument();
    expect(within(snapshot()).getByText(/lists no lots/)).toBeInTheDocument();
    expect(
      within(snapshot()).queryByRole("table", { name: "Snapshot lots" }),
    ).toBeNull();
  });

  it("ends the session on 401 and shows no snapshot", async () => {
    const { bff } = install(history);
    bff.facilityState = () =>
      jsonResponse(401, envelope("UNAUTHORIZED", "Authentication required"));
    await open("/workflow-progress");
    expect(await within(topbar()).findByText("Session active")).toBeVisible();
    fireEvent.change(screen.getByLabelText("World ID"), {
      target: { value: "W-1" },
    });
    fireEvent.change(screen.getByLabelText("Correlation ID"), {
      target: { value: "C-1" },
    });
    await act(async () => {
      fireEvent.click(
        screen.getByRole("button", { name: "Load workflow progress" }),
      );
    });
    expect(
      await within(topbar()).findByRole("link", { name: "Sign in" }),
    ).toBeInTheDocument();
    expect(snapshot()).toHaveTextContent("Sign-in is required");
    expect(within(snapshot()).queryByRole("table")).toBeNull();
  });

  it("does not show an earlier world's snapshot while a new one is pending", async () => {
    const { bff } = install((query) =>
      jsonResponse(
        200,
        timeline([], [], { world_id: query.get("world_id") ?? "" }),
      ),
    );
    bff.withFacilityState(syntheticSnapshot("W-1"));
    await open(LOOKUP);
    expect(
      await within(snapshot()).findByRole("table", { name: "Snapshot lots" }),
    ).toBeInTheDocument();

    let release: (response: Response) => void = () => undefined;
    const answered = globalThis.fetch;
    vi.stubGlobal(
      "fetch",
      (input: RequestInfo | URL, init?: RequestInit): Promise<Response> =>
        String(input) === "/v1/facility-state?world_id=W-2"
          ? new Promise<Response>((resolve) => {
              release = resolve;
            })
          : answered(input, init),
    );
    fireEvent.change(screen.getByLabelText("World ID"), {
      target: { value: "W-2" },
    });
    await act(async () => {
      fireEvent.click(
        screen.getByRole("button", { name: "Load workflow progress" }),
      );
    });
    expect(within(snapshot()).getByRole("status")).toHaveTextContent(
      "Loading the current world snapshot",
    );
    expect(within(snapshot()).queryByRole("table")).toBeNull();
    await act(async () => {
      release(jsonResponse(200, syntheticSnapshot("W-2")));
    });
    expect(
      await within(snapshot()).findByRole("table", { name: "Snapshot lots" }),
    ).toBeInTheDocument();
    expect(snapshot()).toHaveTextContent("W-2");
  });
});
