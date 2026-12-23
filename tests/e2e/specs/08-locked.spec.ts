import { expect, test } from "../helpers/test.js";

/** D3: a LOCKED backend (attended unlock) answers 423 and the SPA tells the
 * owner to run pfctl unlock. */

test.use({ baseURL: process.env.PF_LOCKED_BASE_URL });

test("locked state shows the pfctl unlock page", async ({ page }) => {
  // Sanity: the API behind this caddy really is locked.
  const api = await page.request.get("/api/v1/auth/me");
  expect(api.status()).toBe(423);

  await page.goto("/");
  // The SPA loads (static shell works while locked) and overlays the locked page.
  await expect(page.locator(".overlay[role=alert]")).toBeVisible();
  await expect(page.locator(".overlay")).toContainText("pfctl unlock");
  // Retry stays on the same page while the keys are still locked.
  await page.locator(".overlay").getByRole("button", { name: /تلاش دوباره|Retry/ }).click();
  await expect(page.locator(".overlay[role=alert]")).toBeVisible();
});
