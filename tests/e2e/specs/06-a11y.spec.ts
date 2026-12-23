import AxeBuilder from "@axe-core/playwright";
import { test, expect } from "@playwright/test";
import { apiLogin, env } from "../helpers/session.js";

/** ADD-28: axe-core finds no serious or critical a11y issues on each page. */

test.beforeEach(async ({ context }) => {
  await context.addInitScript(() => {
    window.localStorage.setItem("pf-prefs", JSON.stringify({ language: "en", theme: "light" }));
  });
});

test("login page has no serious or critical axe issues", async ({ page }) => {
  await page.goto("/login");
  const results = await new AxeBuilder({ page }).analyze();
  const serious = results.violations.filter((violation) => {
    return violation.impact === "serious" || violation.impact === "critical";
  });
  expect(serious).toEqual([]);
});

test("chat page has no serious or critical axe issues", async ({ page, context }) => {
  await apiLogin(context, env().ownerEmail, env().ownerNewPassword);
  await page.goto("/");
  await page.getByRole("button", { name: "New chat" }).first().click();
  await expect(page.locator(".composer textarea")).toBeVisible();
  const results = await new AxeBuilder({ page }).analyze();
  const serious = results.violations.filter((violation) => {
    return violation.impact === "serious" || violation.impact === "critical";
  });
  expect(serious).toEqual([]);
});

test("settings page has no serious or critical axe issues", async ({ page, context }) => {
  await apiLogin(context, env().ownerEmail, env().ownerNewPassword);
  await page.goto("/settings");
  await expect(page.locator("ul.sessions li").first()).toBeVisible();
  const results = await new AxeBuilder({ page }).analyze();
  const serious = results.violations.filter((violation) => {
    return violation.impact === "serious" || violation.impact === "critical";
  });
  expect(serious).toEqual([]);
});