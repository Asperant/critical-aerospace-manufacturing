import { fetchWithDeadline } from "../http/fetchWithDeadline";
import type { DiagnosticsResponse } from "../contract/generated";

export type DiagnosticsResult =
  | { status: "ok"; diagnostics: DiagnosticsResponse }
  | { status: "unauthenticated" }
  | { status: "unavailable" };

export class DiagnosticsError extends Error {}

const DIAGNOSTICS_URL = "/v1/diagnostics";
const HEALTH = ["READY", "DEGRADED", "UNAVAILABLE", "NO_DATA"] as const;
const CRITICALITY = ["REQUIRED", "DEGRADABLE", "OPTIONAL"] as const;
const ENVIRONMENT_CLASSES = [
  "LOCAL",
  "INTEGRATION",
  "EVALUATION",
  "DEMO",
  "CI_EPHEMERAL",
] as const;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim() !== "";
}

function isOneOf<T extends string>(
  value: unknown,
  allowed: readonly T[],
): value is T {
  return typeof value === "string" && allowed.includes(value as T);
}

/** Validates the wire shape; identity is never filled in by the browser. */
export function isDiagnosticsResponse(
  value: unknown,
): value is DiagnosticsResponse {
  if (!isRecord(value) || value["contract_version"] !== "bff.diagnostics.v1")
    return false;
  const environment = value["environment"];
  const release = value["release"];
  const capabilities = value["capabilities"];
  if (!isRecord(environment) || !isRecord(release)) return false;
  const releaseKnown =
    release["status"] === "KNOWN" && isText(release["release_id"]);
  const releaseUnknown =
    release["status"] === "UNKNOWN" && release["release_id"] === null;
  return (
    isText(value["generated_at"]) &&
    isText(environment["environment_id"]) &&
    isOneOf(environment["environment_class"], ENVIRONMENT_CLASSES) &&
    (releaseKnown || releaseUnknown) &&
    isText(release["bff_version"]) &&
    isOneOf(value["system_status"], HEALTH) &&
    Array.isArray(capabilities) &&
    capabilities.every(
      (item) =>
        isRecord(item) &&
        isText(item["deployable"]) &&
        isOneOf(item["criticality"], CRITICALITY) &&
        isOneOf(item["status"], HEALTH) &&
        typeof item["detail"] === "string",
    )
  );
}

export async function fetchDiagnostics(
  signal: AbortSignal,
  fetchImpl: typeof fetch = fetch,
  timeoutMs?: number,
): Promise<DiagnosticsResult> {
  let response: Response;
  try {
    response = await fetchWithDeadline(
      DIAGNOSTICS_URL,
      {
        credentials: "include",
        cache: "no-store",
        headers: { Accept: "application/json" },
        signal,
      },
      fetchImpl,
      timeoutMs,
    );
  } catch (error) {
    if (signal.aborted) throw error;
    throw new DiagnosticsError("The BFF could not be reached");
  }
  if (response.status === 401) return { status: "unauthenticated" };
  if (response.status === 404 || response.status === 503)
    return { status: "unavailable" };
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    throw new DiagnosticsError("The BFF reply was not JSON");
  }
  if (response.status === 200 && isDiagnosticsResponse(body))
    return { status: "ok", diagnostics: body };
  if (response.status === 200)
    throw new DiagnosticsError("The BFF reply is not a diagnostics view");
  throw new DiagnosticsError(`Unexpected BFF status ${response.status}`);
}
