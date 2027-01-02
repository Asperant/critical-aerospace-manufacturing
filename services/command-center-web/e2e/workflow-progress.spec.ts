import { expect, test } from "@playwright/test";

import { control, recordTraffic, signIn, WORLD } from "./helpers";

test.beforeEach(async ({ request }) => {
  await control(request, "reset");
});

for (const viewport of [
  { name: "desktop", width: 1280, height: 800 },
  { name: "narrow", width: 390, height: 844 },
  // The WCAG reflow width: the navigation must wrap rather than widen the page.
  { name: "reflow", width: 320, height: 640 },
]) {
  test(`reaches the workflow progress lookup by keyboard (${viewport.name})`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const traffic = recordTraffic(page);
    await signIn(page);

    const link = page
      .getByRole("navigation", { name: "Primary" })
      .getByRole("link", { name: "WORKFLOW" });
    await link.focus();
    await page.keyboard.press("Enter");

    await expect(page).toHaveURL(/\/workflow-progress$/);
    await expect(
      page.getByRole("heading", { level: 1, name: "Workflow progress" }),
    ).toBeVisible();
    await expect(page.getByText(/not a global workflow list/i)).toBeVisible();
    await expect(link).toBeInViewport();
    expect(
      await page.evaluate(
        () =>
          document.documentElement.scrollWidth -
          document.documentElement.clientWidth,
      ),
    ).toBeLessThanOrEqual(0);
    // Nothing is looked up until a world and a correlation are entered.
    expect(
      traffic.urls.filter((url) => /incidents\/timeline/.test(url)),
    ).toEqual([]);
  });
}

// The harness's Automation history is test-only and always empty. This checks
// the browser/BFF boundary, not a real workflow run or the Twin integration.
test("shows an authenticated empty history without claiming an effect", async ({
  page,
}) => {
  const correlation = "C-E2E-EMPTY";
  await signIn(page);
  await page
    .getByRole("navigation", { name: "Primary" })
    .getByRole("link", { name: "WORKFLOW" })
    .click();

  const lookup = page.getByRole("region", {
    name: "Look up by world and correlation",
  });
  await lookup.getByLabel("World ID").fill(WORLD);
  await lookup.getByLabel("Correlation ID").fill(correlation);
  const answered = page.waitForResponse(
    (response) => new URL(response.url()).pathname === "/v1/incidents/timeline",
  );
  await lookup.getByRole("button", { name: "Load workflow progress" }).click();

  const response = await answered;
  expect(response.status()).toBe(200);
  expect([...new URL(response.url()).searchParams]).toEqual([
    ["world_id", WORLD],
    ["correlation_id", correlation],
  ]);
  expect(await response.json()).toMatchObject({
    meta: { world_id: WORLD, correlation_id: correlation },
    events: [],
    records: [],
  });

  const results = page.getByRole("region", {
    name: "Workflow progress results",
  });
  await expect(
    results.getByRole("heading", { name: "No workflow history" }),
  ).toBeVisible();
  const empty = results.getByRole("status");
  await expect(empty).toContainText(
    `Nothing is recorded for world ${WORLD} and correlation ${correlation}.`,
  );
  await expect(empty).toContainText("no effect is verified");
  await expect(results.getByRole("article")).toHaveCount(0);
  await expect(results.getByText("Effect verified")).toHaveCount(0);
});
