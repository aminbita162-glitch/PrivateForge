import { expectAccessible } from "../helpers/a11y.js";
import { newChat, send, settled } from "../helpers/chat.js";
import { useEnglish, useOwnerSession } from "../helpers/session.js";
import { expect, test } from "../helpers/test.js";

/** ADD-28: every page; the pages of the administration are in 14-admin.spec.ts. */
test.beforeEach(async ({ context }) => {
  await useEnglish(context);
});

test("login page", async ({ page }) => {
  await page.goto("/login");
  await expect(page.locator("main.login-page")).toBeVisible();
  await expectAccessible(page);
});

test("chat page with messages", async ({ page, context }) => {
  await useOwnerSession(context);
  await newChat(page);
  await send(page, "accessible message");
  await settled(page, 1);
  await expectAccessible(page);
});

test("projects, documents and memory", async ({ page, context }) => {
  await useOwnerSession(context);
  await page.goto("/projects");
  await page.getByRole("button", { name: "+ New Project" }).click();
  await page.locator("input[name=project]").fill("Accessible");
  await page.getByLabel("Source Prompt").fill("Summarize the project materials.");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page).toHaveURL(/\/chat\/.+/);
  await page.goto("/projects");
  await page.getByRole("button", { name: "Accessible", exact: true }).click();
  await expect(page.getByTestId("project")).toBeVisible();
  await expectAccessible(page);
  await page.getByRole("button", { name: "Import a repository" }).click();
  await expect(page.locator("dialog")).toBeVisible();
  await expectAccessible(page);
  for (const path of ["/documents", "/memory"]) {
    await page.goto(path);
    await expect(page.locator("main h1")).toBeVisible();
    await expectAccessible(page);
  }
});

test("temporary chat with a diff", async ({ page, context }) => {
  await useOwnerSession(context);
  await page.goto("/");
  await page.getByRole("button", { name: "Temporary chat" }).click();
  await expect(page.getByTestId("temporary-note")).toBeVisible();
  await send(page, "```diff\n-old\n+new\n```");
  await settled(page, 1);
  await expectAccessible(page);
});

test("settings page in both themes", async ({ page, context }) => {
  await useOwnerSession(context);
  await page.goto("/settings");
  await expect(page.locator("ul.sessions li").first()).toBeVisible();
  await expectAccessible(page);
  await page.getByLabel("Dark").check();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expectAccessible(page);
});
