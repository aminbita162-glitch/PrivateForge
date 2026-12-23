import { test, expect } from "@playwright/test";
import { apiLogin, env } from "../helpers/session.js";

test.beforeEach(async ({ context }) => {
  await context.addInitScript(() => {
    window.localStorage.setItem("pf-prefs", JSON.stringify({ language: "en", theme: "light" }));
  });
  await apiLogin(context, env().ownerEmail, env().ownerNewPassword);
});

test("streams a reply with usage, then regenerates into a branch", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("nav.sidebar")).toBeVisible();

  await page.getByRole("button", { name: "New chat" }).first().click();
  await expect(page.locator(".composer textarea")).toBeVisible();

  await page.locator(".composer textarea").fill("hello assistant");
  await page.getByRole("button", { name: "Send" }).click();

  // Live tokens arrive through the SSE parser; the mock reply is known.
  const reply = page.locator(".message.assistant").last();
  await expect(reply).toContainText("This is a mock reply.", { timeout: 30_000 });
  // Usage per message (12 in / 6 out with the mock provider).
  await expect(reply.locator(".usage")).toContainText("12");

  // Regenerate: a sibling assistant message grows the branch.
  await page
    .locator(".message.assistant", { has: page.getByRole("button", { name: "Regenerate" }) })
    .last()
    .getByRole("button", { name: "Regenerate" })
    .click();
  await expect(
    page.locator(".message.assistant").last().getByText("Branch 2 of 2"),
  ).toBeVisible();
});

test("stop ends the running stream without breaking the page", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "New chat" }).first().click();
  await page.locator(".composer textarea").fill("stream please");
  await page.getByRole("button", { name: "Send" }).click();

  const stop = page.getByRole("button", { name: "Stop" });
  if ((await stop.count()) > 0 && (await stop.isVisible().catch(() => false))) {
    await stop.click();
  }
  // The composer returns to its idle state and accepts another message.
  await expect(page.getByRole("button", { name: "Send" })).toBeVisible();
  await page.locator(".composer textarea").fill("after stop");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.locator(".message.assistant").last()).toContainText("mock", {
    timeout: 30_000,
  });
});

test("edit of a user message opens a new branch", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "New chat" }).first().click();
  await page.locator(".composer textarea").fill("first draft");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.locator(".message.assistant").last()).toContainText("mock", {
    timeout: 30_000,
  });

  // Edit the first (root) user message: parent_id null starts a new root branch.
  await page
    .locator(".message.user")
    .first()
    .getByRole("button", { name: "Edit" })
    .click();
  await page.locator(".message.user .edit-box textarea").fill("second draft");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(
    page.locator(".message.user").first().getByText("Branch 2 of 2"),
  ).toBeVisible();

  // The branch navigator switches the active leaf back and forth.
  await page.locator(".message.user").first().getByText("Branch 2 of 2").click();
  await expect(page.locator(".message.user").first()).toContainText("first draft");
  await page
    .locator(".message.user")
    .first()
    .getByText(/Branch 1 of 2/)
    .click();
  await expect(page.locator(".message.user").first()).toContainText("second draft");
});

test("sidebar search finds a conversation", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "New chat" }).first().click();
  await page.locator(".composer textarea").fill("needle-in-haystack message");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.locator(".message.assistant").last()).toContainText("mock", {
    timeout: 30_000,
  });

  await page.locator("[data-sidebar-search]").fill("needle-in-haystack");
  await page.locator("[data-sidebar-search]").press("Enter");
  await expect(page.locator(".search-hits .snippet").first()).toContainText(
    "needle-in-haystack",
  );
});