import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { PrivacyBanner } from "../src/features/chat/PrivacyBanner";
import { allowedLevels } from "../src/features/chat/SensitivitySwitch";
import { markOf } from "../src/features/egress/EgressAuditPage";
import type { EgressItem } from "../src/lib/api/schema";
import { frameToEvent, messageStream, type StreamEvent } from "../src/lib/sse/stream";

const ITEM: EgressItem = {
  id: 5,
  ts: "2026-01-02T03:04:05Z",
  conversation_id: "c",
  provider: "mock",
  model_id: "m",
  sensitivity: "SENSITIVE",
  redaction_counts: {},
  payload_sha256: "00",
  status: "ALLOWED",
  verified: true,
};

describe("privacy report", () => {
  it("maps the event and drops malformed numbers", () => {
    const data = JSON.stringify({ counts: { EMAIL: 2, jwt: "x" }, secrets_masked: 1 });
    expect(frameToEvent("privacy.report", data)).toEqual({
      kind: "privacy",
      counts: { EMAIL: 2, jwt: 0 },
      secretsMasked: 1,
    });
  });

  it("mentions a removed secret only when there was one", () => {
    const withSecret = renderToStaticMarkup(
      <PrivacyBanner report={{ counts: { jwt: 1 }, secretsMasked: 1 }} />,
    );
    const without = renderToStaticMarkup(
      <PrivacyBanner report={{ counts: { EMAIL: 1 }, secretsMasked: 0 }} />,
    );
    expect(withSecret).toContain("<strong>");
    expect(without).not.toContain("<strong>");
    expect(without).toContain("EMAIL × 1");
  });
});

describe("sensitivity", () => {
  it("offers only the current level and higher ones", () => {
    expect(allowedLevels("PUBLIC")).toEqual(["PUBLIC", "SENSITIVE", "LOCAL_ONLY"]);
    expect(allowedLevels("SENSITIVE")).toEqual(["SENSITIVE", "LOCAL_ONLY"]);
    expect(allowedLevels("LOCAL_ONLY")).toEqual(["LOCAL_ONLY"]);
    expect(allowedLevels("?")).toEqual(["LOCAL_ONLY"]);
  });
});

describe("egress marks", () => {
  it("separates purged conversations from a broken chain", () => {
    const purged = { ...ITEM, conversation_id: null, verified: false };
    expect(markOf(ITEM, null)).toBe("verified");
    expect(markOf(purged, null)).toBe("purged");
    expect(markOf(purged, 5)).toBe("broken");
    expect(markOf({ ...ITEM, verified: false }, 5)).toBe("broken");
  });
});

describe("refusals of the gateway", () => {
  async function run(code: string): Promise<{ events: StreamEvent[]; calls: number }> {
    let calls = 0;
    const events: StreamEvent[] = [];
    const stream = messageStream({
      startUrl: "/start",
      resumeUrl: (id) => id,
      body: {},
      csrfToken: "t",
      maxAttempts: 2,
      sleep: () => Promise.resolve(),
      fetchImpl: () => {
        calls += 1;
        return Promise.resolve(new Response(JSON.stringify({ error: { code } }), { status: 503 }));
      },
    });
    for await (const event of stream) {
      events.push(event);
    }
    return { events, calls };
  }

  it("shows the code and never sends the text again", async () => {
    expect(await run("REDACTOR_UNAVAILABLE")).toEqual({
      events: [{ kind: "error", code: "REDACTOR_UNAVAILABLE", retriable: false }],
      calls: 1,
    });
  });

  it("still retries other server errors", async () => {
    const { events, calls } = await run("SERVICE_UNAVAILABLE");
    expect(calls).toBe(3);
    expect(events).toEqual([{ kind: "error", code: "STREAM_DISCONNECTED", retriable: false }]);
  });
});
