import { test, expect } from "@playwright/test";
import { apiLogin, env } from "../helpers/session.js";

test.beforeEach(async ({ context }) => {
  await context.addInitScript(() => {
    window.localStorage.setItem("pf-prefs", JSON.stringify({ language: "en", theme: "light" }));
  });
  await apiLogin(context, env().ownerEmail, env().ownerNewPassword);
});

test("lists sessions and revokes another one", async ({ browser, page }) => {
  await page.goto("/settings");
  const list = page.locator("ul.sessions li");
  await expect(list).toHaveCount(1);
  await expect(list.first()).toContainText("This device");

  // A second, parallel session appears in the list.
  const other = await browser.newContext({ ignoreHTTPSErrors: true });
  await other.addInitScript(() => {
    window.localStorage.setItem("pf-prefs", JSON.stringify({ language: "en", theme: "light" }));
  });
  await apiLogin(other, env().ownerEmail, env().ownerNewPassword);
  await expect(list).toHaveCount(2);

  // Revoking the OTHER session is allowed without re-auth (own = logout).
  const foreign = list.filter({ hasNotText: "This device" });
  await foreign.getByRole("button", { name: "Revoke" }).click();
  await expect(list).toHaveCount(1);

  // The revoked session is really gone server-side.
  const response = await other.request.get(`${env().baseUrl}/api/v1/auth/me`);
  expect(response.status()).toBe(401);
  await other.close();
});

test("revoking the own session signs out", async ({ page }) => {
  await page.goto("/settings");
  await page
    .locator("ul.sessions li", { hasText: "This device" })
    .getByRole("button", { name: "Sign out" })
    .click();
  await expect(page).toHaveURL(new RegExp("/login$"));
});