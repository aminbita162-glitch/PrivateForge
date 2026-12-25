import { newChat, send, settled } from "../helpers/chat.js";
import { env, useOwnerSession } from "../helpers/session.js";
import { expect, test } from "../helpers/test.js";

/** G14/G35: zero CSP violations and zero Trusted Types violations on the real
 * dist behind the real Caddy, plus every C1.4 header present on HTML and API. */

const HEADERS: Array<[string, RegExp]> = [
  ["strict-transport-security", /max-age=63072000/],
  ["content-security-policy", /default-src 'none'/],
  ["referrer-policy", /no-referrer/],
  ["x-content-type-options", /nosniff/],
  ["cross-origin-opener-policy", /same-origin/],
  ["cross-origin-resource-policy", /same-origin/],
  ["cross-origin-embedder-policy", /require-corp/],
  ["permissions-policy", /camera=\(\)/],
];

test("no CSP or Trusted Types violation on any page", async ({ page, context }) => {
  await page.goto("/login");
  await expect(page.locator("main.login-page")).toBeVisible();
  await useOwnerSession(context);
  await newChat(page);
  await send(page, "| a | b |\n| --- | --- |\n| 1 | 2 |\n\n```python\nprint(1)\n```");
  await settled(page, 1);
  await expect(page.locator(".message.user .hljs")).toBeVisible();
  await page.goto("/settings");
  await expect(page.locator("ul.sessions li").first()).toBeVisible();
});

test("the default policy sanitizes HTML sinks and refuses script URLs", async ({ page }) => {
  await page.goto("/login");
  await expect(page.locator("main.login-page")).toBeVisible();
  const result = await page.evaluate(() => {
    const box = document.createElement("div");
    box.innerHTML = '<b class="x">kept</b><img src="x" onerror="alert(1)"><script>alert(2)</script>';
    let refused = "";
    try {
      document.createElement("script").src = "/other.js";
    } catch (error) {
      refused = String(error);
    }
    return { html: box.innerHTML, refused };
  });
  expect(result.html).toContain('<b class="x">kept</b>');
  expect(result.html).not.toMatch(/onerror|script|src/i);
  expect(result.refused).toContain("not allowed by the default policy");
});

test.describe("guard self-test", () => {
  test.fail();
  test("an inline style is reported as a violation", async ({ page, violations }) => {
    await page.goto("/login");
    await page.evaluate(() => {
      document.body.setAttribute("style", "color: red");
    });
    await expect.poll(() => violations.length).toBeGreaterThan(0);
  });
});

test("C1.4 headers are present on the HTML shell", async ({ request }) => {
  const response = await request.get(`${env().baseUrl}/`);
  expect(response.status()).toBe(200);
  for (const [name, pattern] of HEADERS) {
    expect(response.headers()[name], name).toMatch(pattern);
  }
  expect(response.headers().server).toBeUndefined();
});

test("the metrics of the backend are not published", async ({ request }) => {
  for (const path of ["/metrics", "/metrics/", "/api/v1/metrics", "/api/../metrics", "//metrics"]) {
    const response = await request.get(`${env().baseUrl}${path}`);
    expect(await response.text(), path).not.toContain("pf_");
    if (path.startsWith("/metrics")) {
      expect(response.status(), path).toBe(404);
    }
  }
});

test("C1.4 headers are present on the API", async ({ request }) => {
  const response = await request.get(`${env().baseUrl}/api/v1/health`);
  expect(response.status()).toBe(200);
  for (const [name, pattern] of HEADERS) {
    expect(response.headers()[name], name).toMatch(pattern);
  }
  expect(response.headers().server).toBeUndefined();
});
