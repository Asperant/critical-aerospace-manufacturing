/** Bound browser requests so a stalled backend cannot leave a view loading forever. */
export const UI_REQUEST_TIMEOUT_MS = 15_000;

export class RequestTimeoutError extends Error {
  constructor() {
    super("The request timed out");
    this.name = "RequestTimeoutError";
  }
}

export async function fetchWithDeadline(
  input: RequestInfo | URL,
  init: RequestInit,
  fetchImpl: typeof fetch = fetch,
  timeoutMs = UI_REQUEST_TIMEOUT_MS,
): Promise<Response> {
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) {
    throw new RangeError("request timeout must be positive");
  }

  const timeoutSignal = AbortSignal.timeout(timeoutMs);
  const callerSignal = init.signal;
  const signal = callerSignal
    ? AbortSignal.any([callerSignal, timeoutSignal])
    : timeoutSignal;

  try {
    return await fetchImpl(input, { ...init, signal });
  } catch (error) {
    if (callerSignal?.aborted) throw error;
    if (timeoutSignal.aborted) throw new RequestTimeoutError();
    throw error;
  }
}
