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
  test(`reaches the unavailable planning view by keyboard (${viewport.name})`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const traffic = recordTraffic(page);
    await signIn(page);

    const link = page
      .getByRole("navigation", { name: "Primary" })
      .getByRole("link", { name: "PLANNING" });
    await link.focus();
    await page.keyboard.press("Enter");

    await expect(page).toHaveURL(/\/planning$/);
    await expect(
      page.getByRole("heading", { name: "No recovery plan available" }),
    ).toBeVisible();
    await expect(page.getByRole("table")).toHaveCount(0);
    await expect(link).toBeInViewport();
    expect(
      await page.evaluate(
        () =>
          document.documentElement.scrollWidth -
          document.documentElement.clientWidth,
      ),
    ).toBeLessThanOrEqual(0);
    // No plan or validation query exists, so none is made.
    expect(
      traffic.urls.filter((url) => /\/v1\/.*(plan|valid)/i.test(url)),
    ).toEqual([]);
  });
}
