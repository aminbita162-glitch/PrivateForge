/** Message stream client (Phase 8 D3): fetch + ReadableStream over the SSE
 * routes `POST /conversations/{id}/messages` and `POST /messages/{id}/resume`.
 *
 * Tracks the last event id of every frame; when the stream dies mid-message it
 * reconnects through the resume route with `Last-Event-ID` and an exponential
 * backoff. A caller abort (the Stop button) never reconnects. The idempotency
 * key of the initial POST is reused for its retries, so the backend dedups.
 */

import { CSRF_HEADER, readCsrfToken } from "../csrf.js";
import { createFrameParser, type SseFrame } from "./parser.js";

function cookieSource(): string {
  return typeof document === "undefined" ? "" : document.cookie;
}

export type StreamEvent =
  | { kind: "start"; messageId: string }
  | { kind: "privacy"; counts: Record<string, number>; secretsMasked: number }
  | { kind: "approval"; approvalId: string }
  | { kind: "token"; delta: string }
  | { kind: "usage"; tokensIn: number; tokensOut: number }
  | { kind: "error"; code: string; retriable: boolean }
  | { kind: "end"; status: string };

export interface MessageStreamOptions {
  startUrl: string;
  /** Resume URL builder; called with the live message id. */
  resumeUrl: (messageId: string) => string;
  body: Record<string, unknown>;
  fetchImpl?: typeof fetch;
  signal?: AbortSignal;
  /** Reconnect attempts after a stream died; default 6. */
  maxAttempts?: number;
  /** First reconnect delay; doubles per attempt; default 500 ms. */
  baseDelayMs?: number;
  sleep?: (ms: number) => Promise<void>;
  csrfToken?: string | null;
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null ? (value as Record<string, unknown>) : {};
}

function asString(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function asNumber(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function asCounts(value: unknown): Record<string, number> {
  return Object.fromEntries(
    Object.entries(asRecord(value)).map(([kind, count]) => [kind, asNumber(count)]),
  );
}

/** Refusals of the privacy gateway: shown at once, the text is never sent again on its own. */
const PRIVACY_REFUSALS: readonly string[] = [
  "REDACTOR_UNAVAILABLE",
  "POLICY_VIOLATION",
  "EXTERNAL_PROVIDER_DISABLED",
];

async function errorCode(response: Response): Promise<string | null> {
  try {
    return asString(asRecord(asRecord(await response.json())["error"])["code"]) || null;
  } catch {
    return null;
  }
}

async function refusalCode(response: Response): Promise<string | null> {
  const code = await errorCode(response);
  return code !== null && PRIVACY_REFUSALS.includes(code) ? code : null;
}

/** Map one backend frame onto the union the UI renders; null = ignore. */
export function frameToEvent(event: string, data: string): StreamEvent | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(data) as unknown;
  } catch {
    return null;
  }
  const fields = asRecord(parsed);
  switch (event) {
    case "message.start":
      return { kind: "start", messageId: asString(fields["id"]) };
    case "privacy.report":
      return {
        kind: "privacy",
        counts: asCounts(fields["counts"]),
        secretsMasked: asNumber(fields["secrets_masked"]),
      };
    case "approval.required":
      return { kind: "approval", approvalId: asString(fields["approval_id"]) };
    case "token":
      return { kind: "token", delta: asString(fields["delta"]) };
    case "usage":
      return {
        kind: "usage",
        tokensIn: asNumber(fields["in"]),
        tokensOut: asNumber(fields["out"]),
      };
    case "error":
      return {
        kind: "error",
        code: asString(fields["code"]),
        retriable: fields["retriable"] === true,
      };
    case "message.end":
      return { kind: "end", status: asString(fields["status"]) };
    default:
      return null;
  }
}

async function* readFrames(
  response: Response,
  feed: (chunk: string) => SseFrame[],
): AsyncGenerator<SseFrame> {
  if (response.body === null) {
    throw new TypeError("stream without body");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  for (;;) {
    const result = await reader.read();
    if (result.done) {
      return;
    }
    for (const frame of feed(decoder.decode(result.value, { stream: true }))) {
      yield frame;
    }
  }
}

export async function* messageStream(
  options: MessageStreamOptions,
): AsyncGenerator<StreamEvent> {
  const fetchImpl = options.fetchImpl ?? fetch;
  const sleep =
    options.sleep ??
    ((ms: number) => {
      return new Promise<void>((resolve) => {
        setTimeout(resolve, ms);
      });
    });
  const maxAttempts = options.maxAttempts ?? 6;
  const baseDelayMs = options.baseDelayMs ?? 500;
  const idempotencyKey = crypto.randomUUID().replaceAll("-", "").slice(0, 24);

  let messageId: string | null = null;
  let lastEventId = 0;
  let attempts = 0;

  for (;;) {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      "Idempotency-Key": idempotencyKey,
    };
    const csrf = options.csrfToken ?? readCsrfToken(cookieSource());
    if (csrf !== null) {
      headers[CSRF_HEADER] = csrf;
    }
    if (messageId !== null) {
      headers["Last-Event-ID"] = String(lastEventId);
    }
    const init: RequestInit = {
      method: "POST",
      credentials: "same-origin",
      headers,
    };
    if (options.signal !== undefined) {
      init.signal = options.signal;
    }
    if (messageId === null) {
      init.body = JSON.stringify(options.body);
    }
    const url = messageId === null ? options.startUrl : options.resumeUrl(messageId);
    try {
      const response = await fetchImpl(url, init);
      if (response.status >= 500 || response.status === 429) {
        const code = response.status === 503 ? await refusalCode(response) : null;
        if (code !== null) {
          yield { kind: "error", code, retriable: false };
          return;
        }
        // Everything else falls through to the reconnect below.
      } else if (!response.ok) {
        yield {
          kind: "error",
          code: (await errorCode(response)) ?? `HTTP_${String(response.status)}`,
          retriable: false,
        };
        return;
      } else {
        const feed = createFrameParser();
        let ended = false;
        for await (const frame of readFrames(response, feed)) {
          if (frame.id !== null && Number.isFinite(Number(frame.id))) {
            lastEventId = Number(frame.id);
          }
          const mapped = frameToEvent(frame.event, frame.data);
          if (mapped === null) {
            continue;
          }
          if (mapped.kind === "start") {
            messageId = mapped.messageId;
          }
          if (mapped.kind === "end") {
            ended = true;
          }
          yield mapped;
        }
        if (ended) {
          return;
        }
      }
    } catch (error) {
      if (isAbort(error)) {
        return;
      }
      // Network failure: fall through to the reconnect below.
    }
    // The stream died without message.end: reconnect with an exponential backoff.
    attempts += 1;
    if (attempts > maxAttempts) {
      yield { kind: "error", code: "STREAM_DISCONNECTED", retriable: false };
      return;
    }
    const delay = Math.min(baseDelayMs * 2 ** (attempts - 1), 30_000);
    try {
      await sleep(delay);
    } catch (error) {
      if (isAbort(error)) {
        return;
      }
    }
  }
}