// BENCH-PERF-UI state visibility measurement for NFR-PERF-005.
// Fixture-backed engineering data only; an accepted WP-PLAT-005 profile is
// required before this measurement can be used as DOD-WP-08 acceptance.
import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { performance } from "node:perf_hooks";

import { expect, test } from "@playwright/test";

const WORLD = "W-SYNTHETIC-TEST";
const WARMUP = Number(process.env["BENCH_WARMUP"] ?? 10);
const SAMPLES = Number(process.env["BENCH_SAMPLES"] ?? 100);
const BUDGET_MS = 3000;

function nearestRank(sorted: number[], p: number): number {
  const index = Math.min(
    sorted.length - 1,
    Math.max(0, Math.ceil((p / 100) * sorted.length) - 1),
  );
  return sorted[index] ?? Number.NaN;
}

function round(value: number): number {
  return Math.round(value * 10) / 10;
}

test("Twin current snapshot becomes visible in the primary overview", async ({
  browser,
  browserName,
  baseURL,
}) => {
  test.skip(
    process.env["BENCH_MODE"] === "acceptance",
    "The fixture benchmark is engineering-only; acceptance uses the deployed-release observer.",
  );
  expect(Number.isInteger(WARMUP) && WARMUP >= 0).toBe(true);
  expect(Number.isInteger(SAMPLES) && SAMPLES >= 20).toBe(true);
  const durations: number[] = [];

  for (let i = 0; i < WARMUP + SAMPLES; i += 1) {
    const context = await browser.newContext({
      ignoreHTTPSErrors: true,
      baseURL: baseURL ?? "",
    });
    const reset = await context.request.post("/__control/twin/reset");
    expect(reset.ok()).toBe(true);
    const login = await context.request.get("/v1/session/login");
    expect(login.ok()).toBe(true);
    const initial = await context.request.get(
      `/v1/facility-state?world_id=${WORLD}`,
    );
    expect(initial.ok()).toBe(true);
    const initialBody = (await initial.json()) as {
      facility: {
        lots: Array<{ lot_id: string; execution_state: string }>;
      };
    };
    const initialLot = initialBody.facility.lots[0];
    expect(initialLot).toBeDefined();

    const page = await context.newPage();
    await page.goto(`/overview?world_id=${WORLD}`);
    await expect(
      page.getByRole("heading", { name: "Facility state" }),
    ).toBeVisible();
    const lotCard = page
      .locator(".lot-card")
      .filter({ hasText: initialLot?.lot_id ?? "" });
    await expect(
      lotCard.getByText(initialLot?.execution_state ?? "", { exact: true }),
    ).toBeVisible();

    const trigger = await context.request.post("/__control/twin/mark-current");
    expect(trigger.ok()).toBe(true);
    const current = (await trigger.json()) as {
      as_of: string;
      lot_id: string;
      execution_state: string;
      hold_state: string;
    };
    const started = performance.now();
    const currentLot = page
      .locator(".lot-card")
      .filter({ hasText: current.lot_id });
    await expect(
      currentLot.getByText(current.execution_state, { exact: true }),
    ).toBeVisible({ timeout: 15_000 });
    await expect(
      currentLot.getByText(current.hold_state, { exact: true }),
    ).toBeVisible();
    const elapsed = performance.now() - started;
    if (i >= WARMUP) durations.push(elapsed);
    await context.close();
  }

  const sorted = [...durations].sort((a, b) => a - b);
  const p95 = nearestRank(sorted, 95);
  const result = {
    requirement:
      "NFR-PERF-005: p95 <= 3 s from Twin snapshot current to updated state " +
      "visible in primary overview",
    benchmark: "BENCH-PERF-UI",
    measurementBoundary: [
      "test Twin fixture changes its first lot to WAITING with a bench material hold and",
      "returns after the new snapshot is current; start is that response, end is the",
      "updated execution and hold states visible on that lot in authenticated /overview",
    ].join(" "),
    dataSource:
      "fixture-backed Twin reader in the Operations BFF browser harness",
    acceptanceStatus: "NOT_ASSESSED_ACCEPTED_PROFILE_REQUIRED",
    acceptedProfile: null,
    browser: `${browserName} ${browser.version()}`,
    transport:
      "loopback HTTPS; one process serves built frontend and Operations BFF",
    pollIntervalMs: 3000,
    warmupDiscarded: WARMUP,
    samples: durations.length,
    unit: "ms",
    min: round(sorted[0] ?? Number.NaN),
    p50: round(nearestRank(sorted, 50)),
    p95: round(p95),
    p99: round(nearestRank(sorted, 99)),
    max: round(sorted.at(-1) ?? Number.NaN),
    budgetMs: BUDGET_MS,
    observedThreshold: p95 <= BUDGET_MS ? "WITHIN_THRESHOLD" : "OVER_THRESHOLD",
    host: {
      cpu: os.cpus()[0]?.model,
      cores: os.cpus().length,
      memoryGiB: Math.round(os.totalmem() / 2 ** 30),
      platform: `${os.platform()} ${os.release()} ${os.arch()}`,
      node: process.version,
    },
    commit: execFileSync("git", ["rev-parse", "HEAD"], {
      encoding: "utf8",
    }).trim(),
    measuredAt: new Date().toISOString(),
  };
  const out = process.env["BENCH_OUT_DIR"] ?? "test-results";
  mkdirSync(out, { recursive: true });
  writeFileSync(
    path.join(out, `bench-ui-state-visibility-${browserName}.json`),
    `${JSON.stringify(result, null, 2)}\n`,
  );
  console.log(JSON.stringify(result));
  expect(durations.every(Number.isFinite)).toBe(true);
});
