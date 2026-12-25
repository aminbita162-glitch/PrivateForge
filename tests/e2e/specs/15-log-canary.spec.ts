import { randomBytes } from "node:crypto";
import { newChat, send, settled } from "../helpers/chat.js";
import { env, readState, useEnglish, useOwnerSession, writeCanaries } from "../helpers/session.js";
import { expect, test } from "../helpers/test.js";

/** Phase 15 D7 (A6, G25): values that must never be in a log go through every kind of input.
 * `scripts/e2e.sh scan` then reads the logs of all services (scripts/log_canary.sh). */
test("values are used everywhere, for the scan of the logs", async ({ page, context }) => {
  test.setTimeout(90_000);
  const { baseUrl, ownerEmail, ownerOneTime, ownerNewPassword } = env();
  const canaries: Record<string, string> = {};
  const canary = (name: string): string => {
    const value = `pfcanary${randomBytes(12).toString("hex")}`;
    canaries[name] = value;
    return value;
  };
  await useEnglish(context);
  await useOwnerSession(context);

  await newChat(page);
  await page.locator(".file-picker input").setInputFiles({
    name: `${canary("file name")}.txt`,
    mimeType: "text/plain",
    buffer: Buffer.from(`notes about ${canary("file content")}`),
  });
  await expect(page.locator(".file-chip")).toHaveCount(1);
  await send(page, `Remember ${canary("message")} and ${canary("address")}@example.org`);
  await settled(page, 1);
  await page.locator("input[type=search]").fill(canary("search in the page"));
  await page.locator("input[type=search]").press("Enter");
  await expect(page.getByText("No results")).toBeVisible();

  const cookies = await context.cookies();
  const csrf = cookies.find(({ name }) => name.includes("csrf"))?.value ?? "";
  const headers = { Origin: baseUrl, "X-CSRF-Token": csrf };
  const api = `${baseUrl}/api/v1`;
  const post = async (path: string, data: object, status: number): Promise<void> => {
    const reply = await context.request.post(`${api}${path}`, { headers, data });
    expect(reply.status(), path).toBe(status);
  };
  await post("/conversations", { title: canary("title") }, 201);
  await post("/projects", { name: canary("project") }, 201);
  await post("/memory", { content: canary("memory") }, 201);
  await post("/conversations", { [canary("unknown field")]: canary("unknown value") }, 422);
  await post(
    "/auth/login",
    { email: `${canary("login")}@example.org`, password: canary("password") },
    401,
  );
  const get = async (path: string, extra: Record<string, string>): Promise<void> => {
    expect((await context.request.get(`${baseUrl}${path}`, { headers: extra })).ok()).toBe(false);
  };
  await get(`/api/v1/conversations/${canary("path")}`, {});
  await get(`/api/v1/nothing?q=${canary("query")}`, {});
  await get("/api/v1/nothing", {
    Authorization: `Bearer ${canary("authorization header")}`,
    Cookie: `other=${canary("cookie")}`,
    "X-Request-ID": canary("request id"),
    "User-Agent": canary("user agent"),
  });

  // An answer that the browser leaves half read: the proxy writes a warning about the request.
  const { models } = (await (await context.request.get(`${api}/models`)).json()) as {
    models: { id: string; display_name: string }[];
  };
  const slow = models.find(({ display_name }) => display_name === "Standard")?.id;
  const made = await context.request.post(`${api}/conversations`, {
    headers,
    data: { model_profile_id: slow },
  });
  const { id } = (await made.json()) as { id: string };
  const started = await page.evaluate(
    async ({ path, token, header }) => {
      const stop = new AbortController();
      const reply = await fetch(path, {
        method: "POST",
        signal: stop.signal,
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": token,
          "Idempotency-Key": crypto.randomUUID(),
          "X-Other": header,
        },
        body: JSON.stringify({ content: "slow" }),
      });
      await reply.body?.getReader().read();
      stop.abort();
      return reply.status;
    },
    {
      path: `/api/v1/conversations/${id}/messages?note=${canary("query of an aborted request")}`,
      token: csrf,
      header: canary("header of an aborted request"),
    },
  );
  expect(started).toBe(200);

  for (const { name, value } of cookies) {
    canaries[`cookie ${name}`] = value;
  }
  writeCanaries({
    ...canaries,
    owner: ownerEmail,
    "one-time password": ownerOneTime,
    "owner password": ownerNewPassword,
    "TOTP secret": readState().totpSecret ?? "",
  });
});
