import { describe, expect, it } from "vitest";
import { messageStream } from "../src/lib/sse/stream.js";

function sse(frames: string[]): Response {
  const text = frames.join("");
  return new Response(text, {
    status: 200,
    headers: { "content-type": "text/event-stream" },
  });
}

function startFrame(id: number, messageId: string): string {
  return `id: ${String(id)}\nevent: message.start\ndata: {"id":"${messageId}","status":"STREAMING"}\n\n`;
}

function tokenFrame(id: number, delta: string): string {
  return `id: ${String(id)}\nevent: token\ndata: {"delta":${JSON.stringify(delta)}}\n\n`;
}

function endFrame(id: number, status: string): string {
  return `id: ${String(id)}\nevent: message.end\ndata: {"status":"${status}"}\n\n`;
}

async function collect(stream: AsyncGenerator): Promise<unknown[]> {
  const events: unknown[] = [];
  for await (const event of stream) {
    events.push(event);
  }
  return events;
}

const calls: Array<{ url: string; headers: Record<string, string> }> = [];

function pathOf(input: unknown): string {
  if (typeof input === "string") {
    return input;
  }
  if (input instanceof URL) {
    return input.href;
  }
  return (input as Request).url;
}

function headersOf(init: RequestInit | undefined): Record<string, string> {
  return (init?.headers ?? {}) as Record<string, string>;
}

function fetchLogging(result: () => Response): typeof fetch {
  const impl: typeof fetch = (input, init) => {
    calls.push({ url: pathOf(input), headers: headersOf(init) });
    return Promise.resolve(result());
  };
  return impl;
}

function reset(): void {
  calls.length = 0;
}

const baseOptions = {
  startUrl: "/api/v1/conversations/c/messages",
  resumeUrl: (id: string) => `/api/v1/messages/${id}/resume`,
  body: { content: "hi" },
};

const noSleep = (): Promise<void> => {
  return Promise.resolve();
};

describe("messageStream", () => {
  it("yields start, tokens, usage, end from a healthy stream", async () => {
    reset();
    const fetchImpl = fetchLogging(() =>
      sse([
        startFrame(1, "m1"),
        tokenFrame(2, "hel"),
        tokenFrame(3, "lo"),
        'id: 4\nevent: usage\ndata: {"in":3,"out":2}\n\n',
        endFrame(5, "COMPLETED"),
      ]),
    );
    const events = await collect(
      messageStream({ ...baseOptions, fetchImpl, csrfToken: "tok" }),
    );
    expect(events).toEqual([
      { kind: "start", messageId: "m1" },
      { kind: "token", delta: "hel" },
      { kind: "token", delta: "lo" },
      { kind: "usage", tokensIn: 3, tokensOut: 2 },
      { kind: "end", status: "COMPLETED" },
    ]);
    expect(calls[0]?.headers["X-CSRF-Token"]).toBe("tok");
    expect(calls[0]?.headers["Idempotency-Key"]).toMatch(/^[A-Za-z0-9]{16,128}$/);
  });

  it("reconnects through resume with Last-Event-ID after a cut", async () => {
    reset();
    let attempt = 0;
    const fetchImpl: typeof fetch = (input, init) => {
      attempt += 1;
      calls.push({ url: pathOf(input), headers: headersOf(init) });
      if (attempt === 1) {
        return Promise.resolve(sse([startFrame(1, "m1"), tokenFrame(2, "hel")]));
      }
      return Promise.resolve(sse([tokenFrame(3, "lo"), endFrame(4, "COMPLETED")]));
    };
    const events = await collect(
      messageStream({ ...baseOptions, fetchImpl, csrfToken: null, sleep: noSleep }),
    );
    expect(events).toEqual([
      { kind: "start", messageId: "m1" },
      { kind: "token", delta: "hel" },
      { kind: "token", delta: "lo" },
      { kind: "end", status: "COMPLETED" },
    ]);
    expect(calls[1]?.url).toBe("/api/v1/messages/m1/resume");
    expect(calls[1]?.headers["Last-Event-ID"]).toBe("2");
    expect(calls[1]?.headers["Idempotency-Key"]).toBe(calls[0]?.headers["Idempotency-Key"]);
  });

  it("sends no Last-Event-ID on the initial POST", async () => {
    reset();
    const fetchImpl = fetchLogging(() => sse([startFrame(1, "m1"), endFrame(2, "COMPLETED")]));
    await collect(messageStream({ ...baseOptions, fetchImpl, csrfToken: null }));
    expect(calls[0]?.headers["Last-Event-ID"]).toBeUndefined();
  });

  it("does not reconnect on a 4xx answer", async () => {
    reset();
    const fetchImpl = fetchLogging(() => new Response("{}", { status: 409 }));
    const events = await collect(
      messageStream({ ...baseOptions, fetchImpl, csrfToken: null }),
    );
    expect(events).toEqual([{ kind: "error", code: "HTTP_409", retriable: false }]);
    expect(calls).toHaveLength(1);
  });

  it("gives up after the maximum attempts", async () => {
    reset();
    const fetchImpl = fetchLogging(() => new Response("{}", { status: 503 }));
    const events = await collect(
      messageStream({
        ...baseOptions,
        fetchImpl,
        csrfToken: null,
        maxAttempts: 2,
        sleep: noSleep,
      }),
    );
    expect(events).toEqual([
      { kind: "error", code: "STREAM_DISCONNECTED", retriable: false },
    ]);
    expect(calls).toHaveLength(3);
  });

  it("retries with backoff after a network failure", async () => {
    reset();
    let attempt = 0;
    const delays: number[] = [];
    const fetchImpl: typeof fetch = () => {
      attempt += 1;
      calls.push({ url: "", headers: {} });
      if (attempt === 1) {
        return Promise.reject(new TypeError("network is down"));
      }
      return Promise.resolve(sse([startFrame(1, "m2"), endFrame(2, "PARTIAL")]));
    };
    const events = await collect(
      messageStream({
        ...baseOptions,
        fetchImpl,
        csrfToken: null,
        baseDelayMs: 10,
        sleep: (ms: number) => {
          delays.push(ms);
          return Promise.resolve();
        },
      }),
    );
    expect(events).toEqual([
      { kind: "start", messageId: "m2" },
      { kind: "end", status: "PARTIAL" },
    ]);
    expect(delays).toEqual([10]);
  });

  it("stops without reconnecting when aborted", async () => {
    reset();
    const controller = new AbortController();
    const fetchImpl: typeof fetch = () => {
      calls.push({ url: "", headers: {} });
      return Promise.reject(new DOMException("aborted", "AbortError"));
    };
    const stream = messageStream({
      ...baseOptions,
      fetchImpl,
      csrfToken: null,
      signal: controller.signal,
    });
    const events = await collect(stream);
    expect(events).toEqual([]);
    expect(calls).toHaveLength(1);
  });

  it("ignores malformed and unknown frames", async () => {
    reset();
    const fetchImpl = fetchLogging(() =>
      sse([
        startFrame(1, "m1"),
        "event: mystery\ndata: {}\n\n",
        "event: token\ndata: not json\n\n",
        endFrame(2, "COMPLETED"),
      ]),
    );
    const events = await collect(
      messageStream({ ...baseOptions, fetchImpl, csrfToken: null }),
    );
    expect(events).toEqual([
      { kind: "start", messageId: "m1" },
      { kind: "end", status: "COMPLETED" },
    ]);
  });

  it("reconnects through a 429 answer", async () => {
    reset();
    let attempt = 0;
    const fetchImpl: typeof fetch = () => {
      attempt += 1;
      if (attempt === 1) {
        return Promise.resolve(new Response("{}", { status: 429 }));
      }
      return Promise.resolve(
        sse([startFrame(1, "m3"), endFrame(2, "COMPLETED")]),
      );
    };
    const events = await collect(
      messageStream({
        ...baseOptions,
        fetchImpl,
        csrfToken: null,
        sleep: noSleep,
      }),
    );
    expect(events).toEqual([
      { kind: "start", messageId: "m3" },
      { kind: "end", status: "COMPLETED" },
    ]);
  });

  it("reads the csrf token from the cookie source when not given", async () => {
    reset();
    const fetchImpl = fetchLogging(() =>
      sse([startFrame(1, "m4"), endFrame(2, "COMPLETED")]),
    );
    const events = await collect(messageStream({ ...baseOptions, fetchImpl }));
    expect(events).toEqual([
      { kind: "start", messageId: "m4" },
      { kind: "end", status: "COMPLETED" },
    ]);
  });

  it("stops when the backoff sleep is aborted", async () => {
    reset();
    let attempt = 0;
    const fetchImpl: typeof fetch = () => {
      attempt += 1;
      calls.push({ url: "", headers: {} });
      return Promise.resolve(new Response("{}", { status: 500 }));
    };
    const events = await collect(
      messageStream({
        ...baseOptions,
        fetchImpl,
        csrfToken: null,
        sleep: () => {
          return Promise.reject(new DOMException("aborted", "AbortError"));
        },
      }),
    );
    expect(events).toEqual([]);
    expect(attempt).toBe(1);
  });
});