import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

test("TEST-UI-VISION scopes image and mask to the selected observation", async ({
  page,
}) => {
  await signIn(page);
  await page.getByRole("link", { name: "INSPECTION", exact: true }).click();
  await page.getByLabel("World", { exact: true }).fill("world-dev-001");
  await page
    .getByLabel("Observation ID")
    .fill("6d1f0a52-3c7e-4b9a-8f21-0e4d5c6b7a81");
  await page.getByRole("button", { name: "Open inspection" }).click();
  const canvas = page.locator("canvas");
  await expect(canvas).toBeVisible();
  const pixel = (x: number, y: number) =>
    canvas.evaluate(
      (c, [a, b]: [number, number]) =>
        Array.from(
          (c as HTMLCanvasElement).getContext("2d")!.getImageData(a, b, 1, 1)
            .data,
        ).slice(0, 3),
      [x, y] as [number, number],
    );
  await expect.poll(() => pixel(252, 120)).toEqual([67, 236, 248]);
  await expect.poll(() => pixel(270, 110)).not.toEqual([220, 220, 220]);
  await page.getByLabel("Masks").uncheck();
  await expect.poll(() => pixel(270, 110)).toEqual([220, 220, 220]);
  await page.getByLabel("Boxes").uncheck();
  await expect.poll(() => pixel(252, 120)).not.toEqual([67, 236, 248]);
  await page.getByRole("button", { name: /UNKNOWN \/ OOD/ }).click();
  await expect(page.getByText(/UNCALIBRATED/)).toBeVisible();
  await expect(page.getByText(/prep-gray-norm-1/)).toBeVisible();
  await page.getByLabel("World", { exact: true }).fill("another-world");
  await page.getByRole("button", { name: "Open inspection" }).click();
  await expect(page.getByRole("alert")).toContainText("unavailable");
  await expect(canvas).toHaveCount(0);
});
