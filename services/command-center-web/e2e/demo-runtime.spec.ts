import { expect, test } from "@playwright/test";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const world = "DEMO-WORLD";
const lot = "DEMO-LOT-001";

function record(result: Record<string, unknown>): void {
  const directory =
    process.env["CAP_DEMO_ARTIFACT_DIR"] ?? "../../evidence/demo-presentation";
  mkdirSync(directory, { recursive: true });
  const filename =
    process.env["CAP_DEMO_BROWSER_STAGE"] === "initial"
      ? "browser-initial-result.json"
      : process.env["CAP_DEMO_BROWSER_STAGE"] === "stale"
        ? "browser-stale-result.json"
        : "browser-result.json";
  writeFileSync(
    join(directory, filename),
    `${JSON.stringify(result, null, 2)}\n`,
    "utf8",
  );
}

test("real Keycloak login and held lot are visible in the demo UI", async ({
  page,
}) => {
  const stage = process.env["CAP_DEMO_BROWSER_STAGE"] ?? "final";
  const stateDirectory =
    process.env["CAP_PLATFORM_STATE_DIR"] ??
    `${process.env["HOME"]}/.local/state/cap-demo`;
  const credentials = readFileSync(
    join(stateDirectory, "credentials.env"),
    "utf8",
  );
  const password = credentials
    .split("\n")
    .find((line) => line.startsWith("CAP_DEMO_USER_PASSWORD="))
    ?.slice("CAP_DEMO_USER_PASSWORD=".length);
  if (!password) throw new Error("CAP_DEMO_USER_PASSWORD is missing");

  await page.goto("/overview");
  await page.getByRole("link", { name: "Sign in" }).click();
  await page.locator("#username").fill("demo.operator");
  await page.locator("#password").fill(password);
  await page.locator("#kc-login").click();
  await expect(page.getByText("Demo Operator")).toBeVisible();
  await page.getByLabel("World ID").fill(world);
  await page.getByRole("button", { name: "Load overview" }).click();

  const session = await page.request.get("/v1/session");
  expect(session.status()).toBe(200);
  const sessionBody = (await session.json()) as { csrf_token?: string };
  if (stage !== "stale") {
    expect(sessionBody.csrf_token).toBeTruthy();
    const producerResponse = await page.request.post(
      `/v1/demo-lab/physical-state?world_id=${world}&lot_id=${lot}`,
      { headers: { "X-CSRF-Token": sessionBody.csrf_token ?? "" } },
    );
    expect(producerResponse.status()).toBe(200);
    const producerBody = (await producerResponse.json()) as {
      world_id?: string;
      lot_id?: string;
      branch_id?: string;
      simulation_run_id?: string;
      simulator_snapshot_sha256?: string;
    };
    expect(producerBody.world_id).toBe(world);
    expect(producerBody.lot_id).toBe(lot);
    expect(producerBody.branch_id).toBe("PRIMARY");
    expect(producerBody.simulation_run_id).toBeTruthy();
    expect(producerBody.simulator_snapshot_sha256).toMatch(/^[a-f0-9]{64}$/);
  }
  // Simulator persistence and Twin reconciliation are separate services. Give
  // the authenticated projection a bounded window to consume the new durable
  // run; a persistent 503 still fails acceptance below.
  let facility = await page.request.get(`/v1/facility-state?world_id=${world}`);
  for (
    let attempt = 0;
    facility.status() === 503 && attempt < 20;
    attempt += 1
  ) {
    await page.waitForTimeout(500);
    facility = await page.request.get(`/v1/facility-state?world_id=${world}`);
  }
  expect(facility.status()).toBe(200);
  const facilityBody = (await facility.json()) as {
    meta?: { freshness?: string; sources?: Array<{ source?: string }> };
  };
  expect(facilityBody.meta?.sources?.[0]?.source).toBe("digital-twin-service");

  if (stage === "stale") {
    expect(facilityBody.meta?.freshness).toBe("STALE");
    await expect(
      page.getByText(
        "Some data may be out of date (STALE). Twin data is stale. Review before acting.",
      ),
    ).toBeVisible();
    await expect(page.getByText("freshness STALE")).toBeVisible();
    await expect(page.getByText("freshness FRESH")).toHaveCount(0);
    const directory =
      process.env["CAP_DEMO_ARTIFACT_DIR"] ??
      "../../evidence/demo-presentation";
    const screenshot = join(directory, "browser-stale.png");
    await page.screenshot({ path: screenshot, fullPage: true });
    record({
      status: "PASS",
      stage,
      world_id: world,
      lot_id: lot,
      facility_state_http_status: facility.status(),
      freshness: facilityBody.meta?.freshness,
      stale_warning_visible: true,
      current_freshness_claim_visible: false,
      screenshot,
    });
    return;
  }

  expect(facilityBody.meta?.freshness).toBe("FRESH");

  const lots = page.getByRole("table", { name: "Production lots" });
  await expect(lots).toContainText(lot);
  const lotRow = lots.getByRole("row").filter({ hasText: lot });
  await expect(lotRow).toHaveCount(1);
  if (stage === "initial") {
    await expect(lotRow.getByRole("cell").nth(3)).not.toHaveText("HELD");
    await expect(
      page.getByText("Nothing needs attention in the reported sources."),
    ).toBeVisible();
    const directory =
      process.env["CAP_DEMO_ARTIFACT_DIR"] ??
      "../../evidence/demo-presentation";
    const screenshot = join(directory, "browser-initial.png");
    await page.screenshot({ path: screenshot, fullPage: true });
    record({
      status: "PASS",
      stage,
      url: page.url(),
      world_id: world,
      lot_id: lot,
      facility_state_http_status: facility.status(),
      has_authenticated_actor: true,
      has_lot: true,
      has_healthy_state: true,
      bff_authenticated: true,
      screenshot,
    });
    return;
  }
  const heldLot = lotRow;
  const lotCells = heldLot.getByRole("cell");
  await expect(lotCells.nth(0)).not.toHaveText("HELD");
  await expect(lotCells.nth(0)).not.toBeEmpty();
  await expect(lotCells.nth(1)).toHaveText("DISPATCHED");
  await expect(lotCells.nth(2)).toContainText("MATERIAL_HOLD:");
  await expect(lotCells.nth(3)).toContainText("DEMO-VISIT-1");
  const quality = page.getByRole("region", { name: "Quality excursion" });
  await expect(quality).toContainText("QUALITY_EXCURSION");
  await expect(
    quality.getByText(
      "Simulator inspection anomaly — inspection-triggered controlled recovery",
    ),
  ).toBeVisible();
  await expect(page.getByText("freshness FRESH")).toBeVisible();
  const showcase = await page.request.get(
    `/v1/showcase?world_id=${world}&lot_id=${lot}`,
  );
  expect(showcase.status()).toBe(200);
  const showcaseBody = (await showcase.json()) as {
    timeline?: Array<{ kind?: string; status?: string }>;
    dispatch?: { status?: string; error_code?: string };
  };
  expect(showcaseBody.timeline?.map((item) => item.kind)).toEqual(
    expect.arrayContaining([
      "SIMULATOR_TRIGGER",
      "COMMAND_ACCEPTED",
      "EVENT_PUBLISHED",
      "TWIN_UPDATED",
      "DISPATCH_BLOCKED",
    ]),
  );
  expect(showcaseBody.dispatch?.status).toBe("REJECTED");
  expect(showcaseBody.dispatch?.error_code).toBe("ACTIVE_HOLD");
  await expect(
    page.getByRole("region", { name: "Operational timeline" }),
  ).toContainText("Dispatch blocked");

  const directory =
    process.env["CAP_DEMO_ARTIFACT_DIR"] ?? "../../evidence/demo-presentation";
  const screenshot = join(directory, "browser-final.png");
  await page.screenshot({ path: screenshot, fullPage: true });
  await page.screenshot({
    path: join(directory, "browser-anomaly.png"),
    fullPage: true,
  });
  record({
    status: "PASS",
    stage,
    url: page.url(),
    world_id: world,
    lot_id: lot,
    facility_state_http_status: facility.status(),
    has_authenticated_actor: true,
    has_lot: true,
    has_held_state: true,
    has_active_hold: true,
    has_quality_excursion: true,
    has_dispatch_blocked: true,
    bff_authenticated: true,
    showcase_authenticated: true,
    has_timeline: true,
    screenshot,
  });
});
