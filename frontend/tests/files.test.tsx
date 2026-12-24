import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { allowedModes, Attachments, sendable } from "../src/features/chat/Attachments";
import type { Attached } from "../src/hooks/useAttachments";
import { stateOf } from "../src/lib/files";
import { frameToEvent, messageStream, type StreamEvent } from "../src/lib/sse/stream";

const READY: Attached = {
  key: "k",
  id: "f",
  name: "screen.png",
  image: true,
  state: "ready",
  percent: 100,
  errorCode: null,
};

describe("state of a file", () => {
  it.each([
    ["PENDING", "PENDING", "scanning"],
    ["CLEAN", "PENDING", "reading"],
    ["CLEAN", "COMPLETED", "ready"],
    ["CLEAN", "UNRELIABLE", "unreliable"],
    ["CLEAN", "ERROR", "blocked"],
    ["CLEAN", "SOMETHING", "blocked"],
    ["INFECTED", "ERROR", "blocked"],
    ["ERROR", "COMPLETED", "blocked"],
  ])("%s and %s is %s", (scan_status, parse_status, state) => {
    expect(stateOf({ scan_status, parse_status })).toBe(state);
  });
});

describe("attachments", () => {
  it("offers only the local model for an unreadable picture", () => {
    expect(allowedModes([READY])).toEqual(["ocr_text", "local_vlm", "sanitized"]);
    expect(allowedModes([READY, { ...READY, state: "unreliable" }])).toEqual(["local_vlm"]);
  });

  it("holds the question back until every file is finished", () => {
    expect(sendable([])).toBe(true);
    expect(sendable([READY])).toBe(true);
    expect(sendable([READY, { ...READY, state: "reading" }])).toBe(false);
    expect(sendable([{ ...READY, state: "blocked" }])).toBe(false);
    expect(sendable([{ ...READY, id: null }])).toBe(false);
    expect(sendable([{ ...READY, state: "unreliable" }])).toBe(true);
    expect(sendable([{ ...READY, image: false, state: "unreliable" }])).toBe(false);
  });

  it("asks what to do with pictures only when there are some", () => {
    const show = (item: Attached): string => {
      return renderToStaticMarkup(
        <Attachments
          items={[item]}
          mode="ocr_text"
          onMode={() => undefined}
          onRemove={() => undefined}
        />,
      );
    };
    expect(show(READY)).toContain("<select");
    expect(show({ ...READY, image: false, name: "a.txt" })).not.toContain("<select");
  });
});

describe("approval events", () => {
  it("maps the event", () => {
    const data = JSON.stringify({ approval_id: "a", preview_url: "/api/v1/files/f" });
    expect(frameToEvent("approval.required", data)).toEqual({ kind: "approval", approvalId: "a" });
  });

  it("shows why a file was refused", async () => {
    const events: StreamEvent[] = [];
    const stream = messageStream({
      startUrl: "/start",
      resumeUrl: (id) => id,
      body: {},
      csrfToken: "t",
      fetchImpl: () => {
        const body = JSON.stringify({ error: { code: "IMAGE_UNRELIABLE" } });
        return Promise.resolve(new Response(body, { status: 409 }));
      },
    });
    for await (const event of stream) {
      events.push(event);
    }
    expect(events).toEqual([{ kind: "error", code: "IMAGE_UNRELIABLE", retriable: false }]);
  });
});
