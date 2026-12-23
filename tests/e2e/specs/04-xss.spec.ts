import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect } from "@playwright/test";
import { apiLogin, env } from "../helpers/session.js";

const corpus = JSON.parse(
  readFileSync(join(import.meta.dirname, "..", "..", "..", "tests", "corpora", "markdown_xss.json"), "utf8"),
) as { payloads: string[] };

test.beforeEach(async ({ context }) => {
  await context.addInitScript(() => {
    window.localStorage.setItem("pf-prefs", JSON.stringify({ language: "en", theme: "light" }));
  });
  await apiLogin(context, env().ownerEmail, env().ownerNewPassword);
});

/** ADD-29 through the real UI: every corpus payload must render inert in the
 * user message bubble (no script, no svg/img/iframe, no event handlers, no
 * javascript: URLs, no style attributes). */
test("markdown XSS corpus renders inert", async ({ page }) => {
  test.setTimeout(240_000);
  await page.goto("/");
  await page.getByRole("button", { name: "New chat" }).first().click();

  for (const payload of corpus.payloads) {
    await page.locator(".composer textarea").fill(payload);
    await page.getByRole("button", { name: "Send" }).click();
    const bubble = page.locator(".message.user").last();
    await expect(bubble).toBeVisible();
    // Wait for the assistant turn so the tree is settled for the next send.
    await expect
      .poll(
        async () => page.locator(".message.assistant").last().textContent(),
        { timeout: 30_000 },
      )
      .toContain("mock");
    const inert = await bubble.evaluate((node) => {
      const bad = node.querySelectorAll("script,svg,img,iframe,style,form,link,meta,input");
      const handlers = [...node.querySelectorAll("*")].filter((el) =>
        [...el.getAttributeNames()].some(
          (name) => name.startsWith("on") || name === "style" || name === "src" || name === "href",
        ),
      );
      return {
        bad: bad.length,
        handlers: handlers.length,
      };
    });
    expect(inert.bad, `payload rendered an element: ${payload}`).toBe(0);
    expect(inert.handlers, `payload kept a dangerous attribute: ${payload}`).toBe(0);
  }
});