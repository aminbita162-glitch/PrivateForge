import { MOCK_REPLY, newChat, send, settled } from "../helpers/chat.js";
import { useEnglish, useOwnerSession } from "../helpers/session.js";
import { expect, test } from "../helpers/test.js";

test.beforeEach(async ({ context }) => {
  await useEnglish(context);
  await useOwnerSession(context);
});

test("streams a reply with usage, then regenerates into a branch", async ({ page }) => {
  await newChat(page);
  await send(page, "hello assistant");
  await settled(page, 1);
  const reply = page.locator(".message.assistant");
  await expect(reply).toContainText(MOCK_REPLY);
  await expect(reply.locator(".usage")).toContainText("12 in / 6 out");

  await reply.getByRole("button", { name: "Regenerate" }).click();
  await expect(reply.getByText("Branch 2 of 2")).toBeVisible();
  await settled(page, 1);
  await expect(reply).toContainText(MOCK_REPLY);
  await expect(page.locator(".message.user")).toHaveCount(1);
});

test("stop cancels the running stream and keeps the partial reply", async ({ page }) => {
  await newChat(page);
  // "Standard" uses the slow mock script: one chunk per second.
  await page.getByTestId("model-picker").selectOption({ label: "Standard" });
  await expect(page.getByTestId("model-picker").locator("option:checked")).toHaveText("Standard");
  await send(page, "stream please");
  await expect(page.locator(".message.streaming")).toContainText("This is");
  await expect(page.locator(".message.user")).toContainText("stream please");
  await page.getByRole("button", { name: "Stop" }).click();
  await settled(page, 1);
  await expect(page.locator(".message.assistant")).toContainText("This is");

  // The server stopped too: a reload shows the same partial text.
  await page.reload();
  await expect(page.locator(".message.assistant")).toContainText("This is");
  await expect(page.locator(".message.assistant")).not.toContainText("reply.");

  await page.getByTestId("model-picker").selectOption({ label: "Fast" });
  await expect(page.getByTestId("model-picker").locator("option:checked")).toHaveText("Fast");
  await send(page, "after stop");
  await settled(page, 2);
  await expect(page.locator(".message.assistant").last()).toContainText(MOCK_REPLY);
});

test("editing a message opens a branch and the navigator switches", async ({ page }) => {
  await newChat(page);
  await send(page, "first draft");
  await settled(page, 1);

  const question = page.locator(".message.user");
  await question.getByRole("button", { name: "Edit" }).click();
  await question.locator(".edit-box textarea").fill("second draft");
  await question.getByRole("button", { name: "Save" }).click();
  await expect(question.getByText("Branch 2 of 2")).toBeVisible();
  await settled(page, 1);
  await expect(question).toContainText("second draft");

  // Each version comes back with its own answer.
  await question.getByText("Branch 2 of 2").click();
  await expect(question).toContainText("first draft");
  await expect(page.locator(".message.assistant")).toContainText(MOCK_REPLY);
  await question.getByText("Branch 1 of 2").click();
  await expect(question).toContainText("second draft");
});

test("sidebar: search, pin and archive", async ({ page }) => {
  await newChat(page);
  await send(page, "needle-in-haystack message");
  await settled(page, 1);

  await page.locator("[data-sidebar-search]").fill("needle-in-haystack");
  await page.locator("[data-sidebar-search]").press("Enter");
  await expect(page.locator(".search-hits .snippet").first()).toContainText("needle-in-haystack");

  const active = page.locator("nav.sidebar li", { has: page.locator(".conversation.active") });
  await active.getByRole("button", { name: "Pin", exact: true }).click();
  await expect(active.getByRole("button", { name: "Unpin" })).toBeVisible();
  await active.getByRole("button", { name: "Archive", exact: true }).click();
  await page.locator("details.archived summary").click();
  await active.getByRole("button", { name: "Unarchive" }).click();
  await expect(active.getByRole("button", { name: "Archive", exact: true })).toBeVisible();
});
