import type { Page } from "@playwright/test";
import { MOCK_REPLY, newChat, send, settled } from "../helpers/chat.js";
import { env, useEnglish, useOwnerSession } from "../helpers/session.js";
import { expect, test } from "../helpers/test.js";

/** Phase 14 D6: dictation and read-aloud with the fake microphone of Chromium and the scripted
 * voice services (tests/net/stub_voice). Browser, Caddy, backend and masking are the real ones. */

test.use({
  permissions: ["microphone"],
  launchOptions: {
    args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
  },
});

const SPOKEN = /^Dictated words with the key \[SECRET:[^\]]+\] end\.$/;
const DICTATION = "dictation";

/** What the browser sent to the server, by path. */
function watch(page: Page): Array<{ url: string; type: string }> {
  const seen: Array<{ url: string; type: string }> = [];
  page.on("request", (request) => {
    seen.push({ url: request.url(), type: request.headers()["content-type"] ?? "" });
  });
  return seen;
}

/** Presses the button and keeps it down. */
async function press(page: Page): Promise<void> {
  await page.getByTestId(DICTATION).hover();
  await page.mouse.down();
}

/** Records for about a second; the fake microphone beeps once a second. */
async function recordForASecond(page: Page): Promise<void> {
  const started = Date.now();
  await expect.poll(() => Date.now() - started, { timeout: 5000 }).toBeGreaterThan(1200);
}

test.beforeEach(async ({ context, page }) => {
  await useEnglish(context);
  await useOwnerSession(context);
  await newChat(page);
});

test("dictated words land in the composer, masked and ready to edit", async ({ page }) => {
  const seen = watch(page);
  const composer = page.locator(".composer textarea");
  const button = page.getByTestId(DICTATION);
  await composer.fill("Before:");
  await press(page);
  await expect(button).toHaveAttribute("data-state", "recording");
  await expect(button).toHaveAttribute("aria-pressed", "true");
  await recordForASecond(page);
  await page.mouse.up();
  await expect(composer).toHaveValue(/^Before: Dictated words with the key \[SECRET:[^\]]+\] end\.$/);
  await expect(button).toHaveAttribute("data-state", "idle");
  expect(await page.content()).not.toContain("ghp_");
  // Nothing was sent as a message, and the sound went to this origin only.
  await expect(page.locator(".message")).toHaveCount(0);
  const uploads = seen.filter(({ url }) => url.endsWith("/api/v1/voice/transcribe"));
  expect(uploads).toHaveLength(1);
  expect(uploads[0]!.type).toContain("multipart/form-data");
  expect(seen.filter(({ url }) => !url.startsWith(env().baseUrl) && !url.startsWith("blob:"))).toEqual([]);

  await composer.fill("edited by hand");
  await page.locator(".composer button[type=submit]").click();
  await settled(page, 1);
  await expect(page.locator(".message.user")).toContainText("edited by hand");
});

test("letting go beside the button ends the recording as well", async ({ page }) => {
  await press(page);
  await expect(page.getByTestId(DICTATION)).toHaveAttribute("data-state", "recording");
  await recordForASecond(page);
  await page.mouse.move(5, 5);
  await page.mouse.up();
  await expect(page.locator(".composer textarea")).toHaveValue(SPOKEN);
});

test("the keyboard switches dictation on and off", async ({ page }) => {
  const button = page.getByTestId(DICTATION);
  await button.focus();
  await page.keyboard.press("Enter");
  await expect(button).toHaveAttribute("data-state", "recording");
  await recordForASecond(page);
  await page.keyboard.press("Enter");
  await expect(page.locator(".composer textarea")).toHaveValue(SPOKEN);
});

test("leaving the page forgets the recording", async ({ page }) => {
  const seen = watch(page);
  await press(page);
  await expect(page.getByTestId(DICTATION)).toHaveAttribute("data-state", "recording");
  await recordForASecond(page);
  await page.goto("/settings");
  await expect(page.getByTestId("dictation-language")).toBeVisible();
  expect(seen.filter(({ url }) => url.includes("/voice/"))).toEqual([]);
});

test("a message is read aloud and nothing of it stays in the browser", async ({ page }) => {
  await send(page, "read this");
  await settled(page, 1);
  const answer = page.locator(".message.assistant");
  await expect(answer).toContainText(MOCK_REPLY);
  const button = answer.getByTestId("read-aloud");
  const spoken = page.waitForResponse((response) => response.url().endsWith("/voice/speak"));
  await button.click();
  const response = await spoken;
  expect(response.status()).toBe(200);
  expect(response.headers()["content-type"]).toBe("audio/wav");
  expect(response.headers()["cache-control"]).toBe("no-store");
  await expect(button).toHaveAttribute("data-state", "playing");
  // Five words of the scripted voice take less than a second.
  await expect(button).toHaveAttribute("data-state", "idle", { timeout: 20_000 });
  await expect(answer.getByRole("alert")).toHaveCount(0);

  const stored = await page.evaluate(async () => ({
    caches: await caches.keys(),
    databases: (await indexedDB.databases()).map(({ name }) => name),
    storage: Object.keys(localStorage),
  }));
  expect(stored).toEqual({ caches: [], databases: [], storage: ["pf-prefs"] });
});

test("without the service only a local voice may read", async ({ page }) => {
  await page.route("**/api/v1/voice/speak", (route) =>
    route.fulfill({
      status: 503,
      contentType: "application/json",
      body: JSON.stringify({ error: { code: "VOICE_UNAVAILABLE", message: "", request_id: "" } }),
    }),
  );
  // The device offers a remote voice only.
  await page.evaluate(() => {
    const remote = { lang: "en-US", localService: false, name: "remote" };
    Object.defineProperty(window.speechSynthesis, "getVoices", { value: () => [remote] });
    Object.defineProperty(window.speechSynthesis, "speak", {
      value: () => {
        document.title = "spoken";
      },
    });
  });
  await send(page, "read this");
  await settled(page, 1);
  const answer = page.locator(".message.assistant");
  await answer.getByTestId("read-aloud").click();
  await expect(answer.getByRole("alert")).toContainText("local voice");
  expect(await page.title()).not.toBe("spoken");
});

test("a refused microphone is explained", async ({ page }) => {
  await page.evaluate(() => {
    navigator.mediaDevices.getUserMedia = () =>
      Promise.reject(new DOMException("denied", "NotAllowedError"));
  });
  await press(page);
  await expect(page.locator(".dictation [role=alert]")).toContainText("permission");
  await expect(page.getByTestId(DICTATION)).toHaveAttribute("data-state", "idle");
});

test("the headers allow the microphone and local sound for this origin only", async ({ page }) => {
  const response = await page.goto("/");
  const headers = response!.headers();
  expect(headers["permissions-policy"]).toBe("camera=(), microphone=(self), geolocation=()");
  expect(headers["content-security-policy"]).toContain("media-src 'self' blob:;");
});
