import { env, freshCode, updateState, useEnglish } from "../helpers/session.js";
import { expect, test } from "../helpers/test.js";
import { codeAt, currentStep } from "../helpers/totp.js";

test.beforeEach(async ({ context }) => {
  await useEnglish(context);
});

test("login with the one-time password, forced change, TOTP enrollment", async ({
  page,
  context,
}) => {
  const e = env();

  await page.goto("/");
  await expect(page).toHaveURL(new RegExp("/login$"));
  await expect(page.locator("main.login-page h1")).toBeVisible();

  // The bootstrap one-time password signs in but forces a password change.
  await page.locator('input[name="email"]').fill(e.ownerEmail);
  await page.locator('input[name="password"]').fill(e.ownerOneTime);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(new RegExp("/password$"));

  await page.locator('input[name="current_password"]').fill(e.ownerOneTime);
  await page.locator('input[name="new_password"]').fill(e.ownerNewPassword);
  await page.getByRole("button", { name: "Change password" }).click();

  // Without TOTP the account must finish its setup: enrollment page with a QR
  // drawn from the otpauth URI by the vendored generator.
  await expect(page).toHaveURL(new RegExp("/enroll$"));
  await expect(page.locator("svg.qr")).toBeVisible();
  const secret = (await page.locator("main.enroll-page code").first().textContent()) ?? "";
  expect(secret).toMatch(/^[A-Z2-7]+=*$/);
  expect(secret.length).toBeGreaterThanOrEqual(16);

  // Two consecutive codes activate TOTP; recovery codes are shown exactly once.
  const step = currentStep();
  await page.locator('input[name="first_code"]').fill(codeAt(secret, step - 1));
  await page.locator('input[name="second_code"]').fill(codeAt(secret, step));
  await page.getByRole("button", { name: "Activate" }).click();
  await expect(page.locator("ul.recovery-codes li")).toHaveCount(10);
  updateState({ totpSecret: secret, totpStep: step });

  await page.getByRole("button", { name: "Continue to the chat" }).click();
  await expect(page).toHaveURL(new RegExp("/chat$"));
  await expect(page.locator("nav.sidebar")).toBeVisible();

  // The enrollment secret is never persisted by the client (D1): only the
  // preference key exists in web storage.
  const storage = await page.evaluate(() =>
    Object.keys(window.localStorage).concat(Object.keys(window.sessionStorage)),
  );
  expect(storage).toEqual(["pf-prefs"]);
  updateState({ owner: await context.cookies() });
});

test("login with password and authenticator code", async ({ page, context }) => {
  test.setTimeout(100_000);
  await page.goto("/login");
  await page.locator('input[name="email"]').fill(env().ownerEmail);
  await page.locator('input[name="password"]').fill(env().ownerNewPassword);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByLabel("Authenticator code").fill(await freshCode());
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.locator("nav.sidebar")).toBeVisible();
  updateState({ second: await context.cookies() });
});

test("wrong password shows the generic error", async ({ page }) => {
  const e = env();
  await page.goto("/login");
  await page.locator('input[name="email"]').fill(e.ownerEmail);
  await page.locator('input[name="password"]').fill("not-the-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toContainText(/wrong/i);
});
