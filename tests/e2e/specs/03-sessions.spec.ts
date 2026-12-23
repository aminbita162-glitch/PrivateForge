import {
  apiLogin,
  env,
  freshCode,
  readState,
  updateState,
  useEnglish,
  useOwnerSession,
} from "../helpers/session.js";
import { expect, test } from "../helpers/test.js";

test.beforeEach(async ({ context }) => {
  await useEnglish(context);
});

test("lists sessions and revokes another one", async ({ browser, page, context }) => {
  test.setTimeout(100_000);
  await useOwnerSession(context);
  const other = await browser.newContext({ ignoreHTTPSErrors: true });
  await other.addCookies(readState().second);
  const me = `${env().baseUrl}/api/v1/auth/me`;
  expect((await other.request.get(me)).status()).toBe(200);

  await page.goto("/settings");
  const foreign = page.locator("ul.sessions li").filter({ hasNotText: "This device" });
  await expect(page.locator("ul.sessions li", { hasText: "This device" })).toHaveCount(1);
  await expect(foreign).toHaveCount(1);
  await foreign.getByRole("button", { name: "Revoke" }).click();
  // Another session ends only after a re-authentication (C4).
  await page.locator('input[name="reauth_password"]').fill(env().ownerNewPassword);
  await page.locator('input[name="reauth_code"]').fill(await freshCode());
  await page.getByRole("button", { name: "Confirm" }).click();
  await expect(foreign).toHaveCount(0);
  // It also replaced the session token that the later specs share.
  updateState({ owner: await context.cookies() });

  // The revoked session is gone on the server, the own one still works.
  expect((await other.request.get(me)).status()).toBe(401);
  expect((await context.request.get(me)).status()).toBe(200);
  await other.close();
});

test("revoking the own session signs out", async ({ page, context }) => {
  test.setTimeout(100_000);
  await apiLogin(context);
  await page.goto("/settings");
  await page
    .locator("ul.sessions li", { hasText: "This device" })
    .getByRole("button", { name: "Sign out" })
    .click();
  await expect(page).toHaveURL(/\/login$/);
  expect((await context.request.get(`${env().baseUrl}/api/v1/auth/me`)).status()).toBe(401);
});
