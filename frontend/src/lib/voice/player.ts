/** Plays the WAV stream of the speech service while it arrives (Phase 14 D2, D4).
 * The samples go straight to the audio output: no file, no address, no cache. */

const HEADER_BYTES = 44;
const SAMPLE_BYTES = 2;
/** Pieces of about a third of a second. */
const PIECE_SAMPLES = 8192;
/** Read this far ahead; the rest waits at the server. */
const AHEAD_SECONDS = 30;

/** Sample rate of a 16 bit mono WAV stream; null for anything else. */
export function sampleRate(header: Uint8Array): number | null {
  if (header.length < HEADER_BYTES) {
    return null;
  }
  const view = new DataView(header.buffer, header.byteOffset, header.byteLength);
  const text = (at: number): string => String.fromCharCode(...header.subarray(at, at + 4));
  const fits =
    text(0) === "RIFF" &&
    text(8) === "WAVE" &&
    text(36) === "data" &&
    view.getUint16(20, true) === 1 &&
    view.getUint16(22, true) === 1 &&
    view.getUint16(34, true) === 16;
  return fits ? view.getUint32(24, true) : null;
}

export function toFloats(bytes: Uint8Array): Float32Array<ArrayBuffer> {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const samples = new Float32Array(Math.floor(bytes.length / SAMPLE_BYTES));
  for (let index = 0; index < samples.length; index += 1) {
    samples[index] = view.getInt16(index * SAMPLE_BYTES, true) / 32768;
  }
  return samples;
}

function joined(first: Uint8Array, second: Uint8Array): Uint8Array {
  const all = new Uint8Array(first.length + second.length);
  all.set(first);
  all.set(second, first.length);
  return all;
}

/** Cuts a stream into its sample rate and pieces of whole samples. */
export async function* pieces(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<{ rate: number; samples: Float32Array<ArrayBuffer> }> {
  const reader = body.getReader();
  let rest: Uint8Array = new Uint8Array(0);
  let rate: number | null = null;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (value !== undefined) {
        rest = joined(rest, value);
      }
      if (rate === null && (done || rest.length >= HEADER_BYTES)) {
        rate = sampleRate(rest);
        if (rate === null) {
          throw new Error("not a WAV stream");
        }
        rest = rest.subarray(HEADER_BYTES);
      }
      const whole = rest.length - (rest.length % SAMPLE_BYTES);
      if (rate !== null && whole > 0 && (done || whole >= PIECE_SAMPLES * SAMPLE_BYTES)) {
        yield { rate, samples: toFloats(rest.subarray(0, whole)) };
        rest = rest.subarray(whole);
      }
      if (done) {
        return;
      }
    }
  } finally {
    // Ends the request as well, so the server stops to speak.
    await reader.cancel().catch(() => undefined);
  }
}

function pause(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, ms);
  });
}

/** A function, because the state changes while the caller waits. */
function closed(context: AudioContext): boolean {
  return context.state === "closed";
}

/** Resolves when the last sample was heard, or soon after the context was closed. */
export async function play(
  context: AudioContext,
  body: ReadableStream<Uint8Array>,
  onStart: () => void,
): Promise<void> {
  let end = 0;
  for await (const { rate, samples } of pieces(body)) {
    if (closed(context)) {
      return;
    }
    const buffer = context.createBuffer(1, samples.length, rate);
    buffer.copyToChannel(samples, 0);
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(context.destination);
    if (end === 0) {
      onStart();
    }
    const start = Math.max(end, context.currentTime);
    source.start(start);
    end = start + buffer.duration;
    while (!closed(context) && end - context.currentTime > AHEAD_SECONDS) {
      await pause(500);
    }
  }
  while (!closed(context) && context.currentTime < end) {
    await pause(100);
  }
}
