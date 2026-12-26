// Fuzzing of the stream parser (Phase 17 D1): the frames must not depend on where the network cuts
// the stream, and no input makes it throw. PF_FUZZ_SECONDS (nightly) keeps it going with new
// seeds; without it the inputs are always the same.
import { describe, expect, it } from "vitest";
import { createFrameParser, type SseFrame } from "../src/lib/sse/parser.js";

const PIECES = [
  "data", "event", "id", "retry", ":", ": ", " ", "\n", "\n\n", "\r", "\r\n", "\r\r", "\u0000", "\ufeff",
  "\u2028", "{\"delta\":\"x\"}", "message.end", "\u0633\u0644\u0627\u0645", "\ud83d\ude00", "data: a\n", "id: 7\n",
  "event: token\n", "__proto__", "x".repeat(300),
];
const ROUNDS = 400;

function generator(seed: number): (below: number) => number {
  let state = seed >>> 0;
  return (below) => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return Math.floor((state / 2 ** 32) * below);
  };
}

function framesOf(chunks: string[]): SseFrame[] {
  const feed = createFrameParser();
  return chunks.flatMap((chunk) => feed(chunk));
}

function round(seed: number): void {
  const next = generator(seed);
  const text = Array.from({ length: next(40) }, () => PIECES[next(PIECES.length)] ?? "").join("");
  const chunks: string[] = [];
  for (let at = 0; at < text.length; ) {
    const end = at + 1 + next(12);
    chunks.push(text.slice(at, end));
    at = end;
  }
  const whole = framesOf([text]);
  expect(framesOf(chunks), `seed ${String(seed)}`).toEqual(whole);
  for (const frame of whole) {
    expect(frame.event).not.toMatch(/[\r\n]/);
    expect(frame.event).not.toBe("");
  }
}

describe("createFrameParser with random streams", () => {
  const seconds = Number(process.env["PF_FUZZ_SECONDS"] ?? "0");

  it("gives the same frames however the stream is cut", { timeout: (seconds + 60) * 1000 }, () => {
    const started = performance.now();
    let seed = Number(process.env["PF_FUZZ_SEED"] ?? "1");
    do {
      for (let count = 0; count < ROUNDS; count += 1) {
        round(seed);
        seed += 1;
      }
    } while (performance.now() - started < seconds * 1000);
  });
});
