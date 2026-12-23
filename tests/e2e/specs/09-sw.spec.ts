import { useOwnerSession } from "../helpers/session.js";
import { expect, test } from "../helpers/test.js";

/** D6: the service worker caches ONLY the static shell; no API response is
 * ever stored. The dedicated test runs with service workers allowed. */

// ignoreHTTPSErrors does not cover the fetch of the worker script, so the browser
// itself has to accept the certificate of the internal test CA.
test.use({
  serviceWorkers: "allow",
  launchOptions: { args: ["--ignore-certificate-errors"] },
});

test("the service worker caches the shell and never the API", async ({
  page,
  context,
}) => {
  await useOwnerSession(context);
  await page.goto("/");

  const ready = await page.evaluate(async () => {
    const reg = await navigator.serviceWorker.ready;
    return reg.active !== null;
  });
  expect(ready).toBe(true);

  // Let a stream of shell requests pass through the worker.
  await page.goto("/settings");

  const cached = await page.evaluate(async () => {
    const names = await caches.keys();
    const urls: string[] = [];
    for (const name of names) {
      const cache = await caches.open(name);
      for (const request of await cache.keys()) {
        urls.push(request.url);
      }
    }
    return urls;
  });
  expect(cached.length).toBeGreaterThan(0);
  expect(cached.some((url) => url.endsWith("/")) || cached.some((u) => u.endsWith("index.html"))).toBe(
    true,
  );
  const apiUrls = cached.filter((url) => url.includes("/api/"));
  expect(apiUrls).toEqual([]);
});
