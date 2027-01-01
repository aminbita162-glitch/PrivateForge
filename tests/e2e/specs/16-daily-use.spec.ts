import { expectAccessible } from "../helpers/a11y.js";
import { MOCK_REPLY, newChat, send, settled } from "../helpers/chat.js";
import { useEnglish, useOwnerSession } from "../helpers/session.js";
import { expect, test } from "../helpers/test.js";

/** Phase 18: dashboard, gallery, resumed conversations and the mark of attached files. */

// The worker looks for new jobs every few seconds.
test.describe.configure({ timeout: 120_000 });

test.beforeEach(async ({ context }) => {
  await useEnglish(context);
  await useOwnerSession(context);
});

test("the dashboard shows mode, model and state, and leads to the chat", async ({ page }) => {
  await page.goto("/dashboard");
  await expect(page.getByTestId("dashboard-mode")).toContainText("Privacy Gateway");
  await expect(page.getByTestId("dashboard-model")).toContainText("Fast");
  await expect(page.getByTestId("dashboard-status")).toContainText("Backend reachable");
  await expectAccessible(page);
  await page.setViewportSize({ width: 360, height: 740 });
  const overflow = await page
    .locator("main")
    .evaluate((main) => main.scrollWidth - main.clientWidth);
  expect(overflow).toBe(0);
  await page.getByRole("button", { name: "Open chat" }).click();
  await expect(page).toHaveURL(/\/chat$/);
});

test("the dashboard says when the backend does not answer", async ({ page }) => {
  await page.route("**/api/v1/health", (route) => route.abort());
  await page.goto("/dashboard");
  await expect(page.getByTestId("dashboard-status")).toContainText("Backend not reachable");
});

test("a conversation goes on with its files after a reload", async ({ page }) => {
  await newChat(page);
  const buffer = await page.screenshot();
  await page
    .locator(".file-picker input")
    .setInputFiles({ name: "daily-use.png", mimeType: "image/png", buffer });
  await expect(page.locator(".attachments")).toContainText("Attached files: 1");
  await expect(page.locator(".file-chip")).toHaveAttribute("data-state", "ready", {
    timeout: 90_000,
  });
  await send(page, "first question");
  await settled(page, 1);
  await expect(page.getByTestId("attached")).toHaveText("Attached files: 1");
  await expect(page.getByTestId("resumed-note")).toHaveCount(0);

  await page.reload();
  await expect(page.getByTestId("resumed-note")).toBeVisible();
  await expect(page.locator(".message.user")).toContainText("first question");
  await expect(page.locator(".message.assistant")).toContainText(MOCK_REPLY);
  await expect(page.getByTestId("attached")).toHaveText("Attached files: 1");
  await expectAccessible(page);

  // The next question is sent together with what was said before the reload.
  await send(page, "second question");
  await settled(page, 2);
  await page.getByRole("button", { name: "Show what is sent" }).click();
  const drawer = page.getByRole("complementary", { name: "What leaves this server" });
  await expect(drawer).toContainText("first question");
  await expect(drawer).toContainText("second question");

  await newChat(page);
  await expect(page.getByTestId("resumed-note")).toHaveCount(0);
  // The list of conversations is longer than the window; the microphone is in view all the same.
  await page.evaluate(() => {
    window.scrollTo(0, 0);
  });
  await expect(page.getByTestId("dictation")).toBeInViewport({ ratio: 1 });

  await page.goto("/dashboard");
  await page.getByRole("button", { name: "Open files and images" }).click();
  await expect(page).toHaveURL(/\/files$/);
  const item = page.getByTestId("gallery-item").filter({ hasText: "daily-use.png" }).first();
  await expect(item.getByRole("img")).toHaveAttribute("src", /^blob:/);
  await expectAccessible(page);
  const download = page.waitForEvent("download");
  await item.getByRole("button", { name: "Download" }).click();
  expect((await download).suggestedFilename()).toBe("daily-use.png");
});
