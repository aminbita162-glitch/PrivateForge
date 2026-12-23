import type { Page } from "@playwright/test";
import { expect } from "./test.js";

export const MOCK_REPLY = "This is a mock reply.";

export async function newChat(page: Page): Promise<void> {
  await page.goto("/");
  await page.locator("nav.sidebar > button.primary").click();
  await expect(page).toHaveURL(/\/chat\/[0-9a-f-]{36}$/);
  await expect(page.locator(".composer textarea")).toBeVisible();
}

export async function send(page: Page, text: string): Promise<void> {
  await page.locator(".composer textarea").fill(text);
  await page.locator(".composer button[type=submit]").click();
}

/** The stream is over: the composer offers Send and the tree holds `replies` answers. */
export async function settled(page: Page, replies: number): Promise<void> {
  await expect(page.locator(".composer button[type=submit]")).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".message.streaming")).toHaveCount(0);
  await expect(page.locator(".message.assistant")).toHaveCount(replies);
}
