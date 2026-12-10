// WP-UI-009, TEST-UI-009-002 (TEST-UI-DIAG): diagnostics view over the BFF contract.
import { act, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { App } from "../App";
import { SessionProvider } from "../session/SessionProvider";
import { FakeBff, jsonResponse } from "../test/fakeBff";
import { contractDiagnostics } from "../test/fixtures";

async function renderAt(path: string, bff: FakeBff) {
  bff.install();
  render(
    <MemoryRouter initialEntries={[path]}>
      <SessionProvider>
        <App />
      </SessionProvider>
    </MemoryRouter>,
  );
  await act(async () => undefined);
  await act(async () => undefined);
  return bff;
}

describe("diagnostics view (WP-UI-009, FR-UI-009)", () => {
  it("shows environment, release, world and capability health", async () => {
    const bff = await renderAt(
      "/diagnostics?world_id=W-SYNTHETIC-1",
      new FakeBff(),
    );
    expect(bff.paths()).toContain("GET /v1/diagnostics");
    expect(
      screen.getByRole("heading", { level: 1, name: "Diagnostics" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("ENV-SYNTHETIC-TEST (INTEGRATION)"),
    ).toBeInTheDocument();
    expect(screen.getByText("W-SYNTHETIC-1")).toBeInTheDocument();
    const table = screen.getByRole("table", { name: "Capability health" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(1 + contractDiagnostics().capabilities.length);
    const scheduler = within(table).getByRole("row", {
      name: /scheduler-service/,
    });
    expect(within(scheduler).getByText("NO_DATA")).toHaveClass(
      "status-neutral",
    );
    expect(screen.getByText("DEGRADED")).toHaveClass("status-warning");
  });

  it("states an undeclared release and an unselected world instead of guessing", async () => {
    const body = contractDiagnostics();
    body.release = { ...body.release, status: "UNKNOWN", release_id: null };
    const bff = new FakeBff();
    bff.diagnostics = () => jsonResponse(200, body);
    await renderAt("/diagnostics", bff);
    expect(screen.getByText(/not declared/)).toBeInTheDocument();
    expect(screen.getByText("UNKNOWN")).toHaveClass("status-neutral");
    expect(screen.getByText(/none selected/)).toBeInTheDocument();
  });

  it("reports a BFF without diagnostics as unavailable", async () => {
    const bff = new FakeBff();
    bff.diagnostics = () => jsonResponse(404);
    await renderAt("/diagnostics", bff);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Diagnostics are not available",
    );
  });

  it("does not call the BFF before sign-in", async () => {
    const bff = new FakeBff();
    bff.session = null;
    await renderAt("/diagnostics", bff);
    expect(bff.paths()).not.toContain("GET /v1/diagnostics");
    expect(screen.getByText("Sign-in required.")).toBeInTheDocument();
  });
});
