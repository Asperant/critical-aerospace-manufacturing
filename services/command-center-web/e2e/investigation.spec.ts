import { expect, test } from "@playwright/test";

test.describe("RCA investigation workspace", () => {
  test("does not present missing assessment data as a root-cause finding", async ({
    page,
  }) => {
    await page.goto("/investigation?incident_id=INC-E2E-17");
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: "Investigation workspace",
      }),
    ).toBeVisible();
    await expect(page.getByText("INC-E2E-17")).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "Assessment unavailable" }),
    ).toBeVisible();
    await expect(
      page.getByText(/No cause is presented as confirmed/),
    ).toBeVisible();
    await expect(page.getByText(/Confirmed root cause/)).toHaveCount(0);
  });
});
