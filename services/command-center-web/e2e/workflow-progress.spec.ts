import { expect, test } from "@playwright/test";

import { control, recordTraffic, signIn } from "./helpers";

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
