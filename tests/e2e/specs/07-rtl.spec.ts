import { test, expect } from "@playwright/test";
import { apiLogin, env } from "../helpers/session.js";

/** D5: the layout mirrors for the RTL UI language; assertions are DOM-level,
 * no pixel screenshots. Persian is the default UI language. */

test.beforeEach(async ({ context }) => {
  await apiLogin(context, env().ownerEmail, env().ownerNewPassword);
});

test("fa is the default UI language and mirrors the layout", async ({ page }) => {
  await page.goto("/");
  // <html dir=rtl lang=fa> after the preference effect ran.
  await expect
    .poll(async () => page.evaluate(() => document.documentElement.dir))
    .toBe("rtl");
  expect(await page.evaluate(() => document.documentElement.lang)).toBe("fa");

  // The chat page renders Persian strings and the composer is dir=auto.
  await page.getByRole("button", { name: /گفتگوی جدید/ }).first().click();
  const composer = page.locator(".composer textarea");
  await expect(composer).toBeVisible();
  expect(await composer.getAttribute("dir")).toBe("auto");
  expect(await composer.getAttribute("placeholder")).toContain("پیام");

  // Message bodies are dir=auto regardless of the UI language.
  await composer.fill("سلام");
  await page.getByRole("button", { name: "ارسال" }).click();
  const bubble = page.locator(".message.user").last();
  await expect(bubble).toBeVisible();
  expect(await page.locator(".markdown").first().getAttribute("dir")).toBe("auto");
});

test("switching to en flips the document direction", async ({ page }) => {
  await page.goto("/settings");
  await page.getByText("English").locator("input").check();
  await expect
    .poll(async () => page.evaluate(() => document.documentElement.dir))
    .toBe("ltr");
  expect(await page.evaluate(() => document.documentElement.lang)).toBe("en");
});