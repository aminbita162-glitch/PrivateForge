import { test, expect } from "@playwright/test";
import { env } from "../helpers/session.js";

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

test.beforeEach(async ({ context }) => {
  await context.addInitScript(() => {
    (window as unknown as { __csp: unknown[] }).__csp = [];
    document.addEventListener("securitypolicyviolation", (event) => {
      const w = window as unknown as { __csp: unknown[] };
      w.__csp.push({
        directive: (event as SecurityPolicyViolationEvent).violatedDirective,
        uri: (event as SecurityPolicyViolationEvent).blockedURI,
      });
    });
  });
});

test("no CSP or Trusted Types violations while using the app", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") {
      errors.push(message.text());
    }
  });
  page.on("pageerror", (error) => {
    errors.push(String(error));
  });

  await page.goto("/login");
  await expect(page.locator("main.login-page")).toBeVisible();
  await page.goto("/");
  await expect(page.locator("main.login-page")).toBeVisible();

  const violations = await page.evaluate(() => {
    const w = window as unknown as { __csp: unknown[] };
    return w.__csp;
  });
  expect(violations).toEqual([]);
  const cspErrors = errors.filter((text) => {
    return /content security policy|trusted types|refused/i.test(text);
  });
  expect(cspErrors).toEqual([]);
});

test("C1.4 headers are present on the HTML shell", async ({ request }) => {
  const response = await request.get(`${env().baseUrl}/`);
  expect(response.status()).toBe(200);
  for (const [name, pattern] of HEADERS) {
    expect(response.headers()[name], name).toMatch(pattern);
  }
  expect(response.headers().server).toBeUndefined();
});

test("C1.4 headers are present on the API", async ({ request }) => {
  const response = await request.get(`${env().baseUrl}/api/v1/health`);
  expect(response.status()).toBe(200);
  for (const [name, pattern] of HEADERS) {
    expect(response.headers()[name], name).toMatch(pattern);
  }
  expect(response.headers().server).toBeUndefined();
});