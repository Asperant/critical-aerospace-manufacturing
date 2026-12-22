import { describe, expect, it, vi } from "vitest";

import {
  fetchWithDeadline,
  RequestTimeoutError,
  UI_REQUEST_TIMEOUT_MS,
} from "./fetchWithDeadline";

describe("fetchWithDeadline", () => {
  it.each([0, -1, Number.NaN, Number.POSITIVE_INFINITY])(
    "rejects invalid timeout %s before calling fetch",
    async (timeoutMs) => {
      const fetchMock = vi.fn<typeof fetch>();

      await expect(
        fetchWithDeadline("/v1/overview", {}, fetchMock, timeoutMs),
      ).rejects.toThrow(RangeError);
      expect(fetchMock).not.toHaveBeenCalled();
    },
  );

  it("uses a bounded deadline and rejects a stalled request", async () => {
    let requestSignal: AbortSignal | null | undefined;
    const fetchMock = vi.fn<typeof fetch>((_input, init) => {
      requestSignal = init?.signal;
      return new Promise<Response>((_resolve, reject) => {
        requestSignal?.addEventListener(
          "abort",
          () => reject(requestSignal?.reason),
          { once: true },
        );
      });
    });

    await expect(
      fetchWithDeadline(
        "/v1/overview",
        { signal: new AbortController().signal },
        fetchMock,
        20,
      ),
    ).rejects.toBeInstanceOf(RequestTimeoutError);
    expect(requestSignal?.aborted).toBe(true);
    expect(UI_REQUEST_TIMEOUT_MS).toBe(15_000);
  });

  it("preserves caller cancellation instead of reporting a timeout", async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn<typeof fetch>((_input, init) => {
      const signal = init?.signal;
      return new Promise<Response>((_resolve, reject) => {
        signal?.addEventListener("abort", () => reject(signal.reason), {
          once: true,
        });
      });
    });
    const request = fetchWithDeadline(
      "/v1/overview",
      { signal: controller.signal },
      fetchMock,
    );
    controller.abort();

    await expect(request).rejects.not.toBeInstanceOf(RequestTimeoutError);
  });
});
