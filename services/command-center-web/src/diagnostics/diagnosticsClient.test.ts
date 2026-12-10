import { describe, expect, it, vi } from "vitest";

import { contractDiagnostics } from "../test/fixtures";
import { jsonResponse } from "../test/fakeBff";
import {
  DiagnosticsError,
  fetchDiagnostics,
  isDiagnosticsResponse,
} from "./diagnosticsClient";

function replying(status: number, body?: unknown) {
  return vi.fn<typeof fetch>(async () => jsonResponse(status, body));
}

const signal = () => new AbortController().signal;

describe("fetchDiagnostics", () => {
  it("reads the contract view through the BFF with the session cookie", async () => {
    const fetchMock = replying(200, contractDiagnostics());
    const result = await fetchDiagnostics(signal(), fetchMock);
    expect(result).toEqual({
      status: "ok",
      diagnostics: contractDiagnostics(),
    });
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe("/v1/diagnostics");
    expect(init?.credentials).toBe("include");
    expect(init?.cache).toBe("no-store");
  });

  it("maps 401 to an expired session and 404/503 to unavailable", async () => {
    expect(await fetchDiagnostics(signal(), replying(401))).toEqual({
      status: "unauthenticated",
    });
    expect(await fetchDiagnostics(signal(), replying(404, {}))).toEqual({
      status: "unavailable",
    });
    expect(await fetchDiagnostics(signal(), replying(503, {}))).toEqual({
      status: "unavailable",
    });
  });

  it("rejects replies that are not a diagnostics view", async () => {
    await expect(
      fetchDiagnostics(signal(), replying(200, { contract_version: "x" })),
    ).rejects.toBeInstanceOf(DiagnosticsError);
  });
});

describe("isDiagnosticsResponse", () => {
  it("accepts the contract fixture", () => {
    expect(isDiagnosticsResponse(contractDiagnostics())).toBe(true);
  });

  it("refuses a release id with UNKNOWN status and an unknown health state", () => {
    const unknown = contractDiagnostics();
    unknown.release = { ...unknown.release, status: "UNKNOWN" };
    expect(isDiagnosticsResponse(unknown)).toBe(false);
    const health = contractDiagnostics() as unknown as {
      capabilities: Record<string, unknown>[];
    };
    health.capabilities[0] = { ...health.capabilities[0], status: "OK" };
    expect(isDiagnosticsResponse(health)).toBe(false);
  });
});
