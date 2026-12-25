import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../src/lib/api/client";
import { errorText } from "../src/lib/errors";
import { languageOf, localVoice, readable, speakOnDevice } from "../src/lib/voice/device";
import { pieces, play, sampleRate, toFloats } from "../src/lib/voice/player";
import { microphoneError, recordingType, startRecording } from "../src/lib/voice/recording";

const PERSIAN = "\u0633\u0644\u0627\u0645 \u062f\u0646\u06cc\u0627";

function header(rate = 22_050, channels = 1): Uint8Array {
  const bytes = new Uint8Array(44);
  const view = new DataView(bytes.buffer);
  const text = (at: number, value: string): void => {
    bytes.set(new TextEncoder().encode(value), at);
  };
  text(0, "RIFF");
  text(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, channels, true);
  view.setUint32(24, rate, true);
  view.setUint16(34, 16, true);
  text(36, "data");
  return bytes;
}

function streamOf(bytes: Uint8Array, size: number): ReadableStream<Uint8Array> {
  let at = 0;
  return new ReadableStream({
    pull(controller) {
      if (at >= bytes.length) {
        controller.close();
        return;
      }
      controller.enqueue(bytes.slice(at, at + size));
      at += size;
    },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("container of a recording", () => {
  it("prefers WebM with Opus and falls back to MP4", () => {
    expect(recordingType(() => true)).toBe("audio/webm;codecs=opus");
    expect(recordingType((type) => type.startsWith("audio/mp4"))).toBe("audio/mp4;codecs=mp4a.40.2");
    expect(recordingType((type) => type === "audio/mp4")).toBe("audio/mp4");
    expect(recordingType((type) => type.startsWith("audio/ogg"))).toBeNull();
  });

  it("names the reason when there is no sound", () => {
    const code = (name: string): string => microphoneError(new DOMException("x", name)).code;
    expect(code("NotAllowedError")).toBe("MIC_DENIED");
    expect(code("SecurityError")).toBe("MIC_DENIED");
    expect(code("NotFoundError")).toBe("MIC_MISSING");
    expect(code("NotReadableError")).toBe("MIC_UNSUPPORTED");
    expect(microphoneError("text").code).toBe("MIC_UNSUPPORTED");
  });

  it("does not ask for the microphone when nothing can be recorded", async () => {
    vi.stubGlobal("MediaRecorder", undefined);
    await expect(startRecording()).rejects.toMatchObject({ code: "MIC_UNSUPPORTED" });
  });
});

describe("recorder", () => {
  class FakeRecorder extends EventTarget {
    static isTypeSupported = (type: string): boolean => type === "audio/mp4";
    state = "inactive";
    start(): void {
      this.state = "recording";
    }
    stop(): void {
      this.state = "inactive";
      this.dispatchEvent(Object.assign(new Event("dataavailable"), { data: new Blob(["sound"]) }));
      this.dispatchEvent(new Event("stop"));
    }
  }
  const stopTrack = vi.fn();

  function install(): void {
    stopTrack.mockClear();
    vi.stubGlobal("MediaRecorder", FakeRecorder);
    vi.stubGlobal("navigator", {
      mediaDevices: {
        getUserMedia: () => Promise.resolve({ getTracks: () => [{ stop: stopTrack }] }),
      },
    });
  }

  it("returns the sound and lets the microphone go", async () => {
    install();
    const audio = await (await startRecording()).stop();
    expect([audio.type, await audio.text()]).toEqual(["audio/mp4", "sound"]);
    expect(stopTrack).toHaveBeenCalledTimes(1);
  });

  it("lets the microphone go when it is cancelled", async () => {
    install();
    (await startRecording()).cancel();
    expect(stopTrack).toHaveBeenCalledTimes(1);
  });
});

describe("speech stream", () => {
  it("reads the sample rate of 16 bit mono only", () => {
    expect(sampleRate(header())).toBe(22_050);
    expect(sampleRate(header(16_000))).toBe(16_000);
    expect(sampleRate(header(22_050, 2))).toBeNull();
    expect(sampleRate(new Uint8Array(44))).toBeNull();
    expect(sampleRate(new Uint8Array(10))).toBeNull();
  });

  it("converts samples", () => {
    const bytes = new Uint8Array(new Int16Array([0, 16_384, -32_768]).buffer);
    expect([...toFloats(bytes)]).toEqual([0, 0.5, -1]);
  });

  it.each([1, 7, 45, 5000, 100_000])("loses no sample in chunks of %i bytes", async (size) => {
    const samples = Int16Array.from({ length: 20_001 }, (_, index) => index);
    const bytes = new Uint8Array(44 + samples.length * 2);
    bytes.set(header());
    bytes.set(new Uint8Array(samples.buffer), 44);
    const found: number[] = [];
    for await (const piece of pieces(streamOf(bytes, size))) {
      expect(piece.rate).toBe(22_050);
      found.push(...piece.samples);
    }
    expect(found).toEqual([...samples].map((value) => value / 32_768));
  });

  it("refuses anything that is no WAV stream", async () => {
    const first = pieces(streamOf(new Uint8Array(100), 100)).next();
    await expect(first).rejects.toThrow("not a WAV stream");
  });

  it("ends the request when the listener stops", async () => {
    const cancel = vi.fn();
    const chunk = new Uint8Array(44 + 40_000);
    chunk.set(header());
    const body = new ReadableStream<Uint8Array>({
      pull(controller) {
        controller.enqueue(chunk.slice());
      },
      cancel,
    });
    const context = {
      state: "running",
      currentTime: 0,
      destination: null,
      createBuffer: () => ({ duration: 1, copyToChannel: () => undefined }),
      createBufferSource: () => ({ connect: () => undefined, start: () => undefined }),
    };
    const started = vi.fn(() => {
      context.state = "closed";
    });
    await play(context as unknown as AudioContext, body, started);
    expect(started).toHaveBeenCalledTimes(1);
    expect(cancel).toHaveBeenCalledTimes(1);
  });
});

describe("voices of the device", () => {
  const voice = (lang: string, localService: unknown): SpeechSynthesisVoice =>
    ({ lang, localService }) as SpeechSynthesisVoice;

  it("takes only voices that are marked as local", () => {
    const local = voice("fa_IR", true);
    expect(localVoice([voice("fa-IR", false), voice("fa", undefined), local], "fa")).toBe(local);
    expect(localVoice([voice("fa-IR", false)], "fa")).toBeNull();
    expect(localVoice([voice("fa-IR", "true")], "fa")).toBeNull();
    expect(localVoice([voice("en-US", true)], "fa")).toBeNull();
    expect(localVoice([], "en")).toBeNull();
  });

  it("knows the language of a text", () => {
    expect(languageOf("Hello there")).toBe("en");
    expect(languageOf(`${PERSIAN} Kubernetes`)).toBe("fa");
    expect(languageOf("12")).toBe("en");
  });

  it("leaves code, links and masked values out", () => {
    const text = "**Run** `x` [1]\n```sh\nrm -rf\n```\nSee [docs](https://a.test) [SECRET:KEY:1]";
    expect(readable(text).split(/\s+/)).toEqual(["Run", "x", "See", "docs"]);
    expect(readable("before\n```\nopen block")).toBe("before");
  });

  it("never speaks with a remote voice", async () => {
    const speak = vi.fn();
    const speechSynthesis = { getVoices: () => [voice("en-US", false)], speak };
    vi.stubGlobal("window", { speechSynthesis });
    const signal = new AbortController().signal;
    await expect(speakOnDevice("Hello", signal, () => undefined)).resolves.toBe(false);
    expect(speak).not.toHaveBeenCalled();
  });

  it("speaks with the local voice", async () => {
    class Utterance extends EventTarget {
      voice: unknown = null;
      lang = "";
      constructor(readonly text: string) {
        super();
      }
    }
    const local = voice("en-GB", true);
    const spoken: Utterance[] = [];
    const speechSynthesis = {
      getVoices: () => [voice("en-US", false), local],
      speak: (utterance: Utterance) => {
        spoken.push(utterance);
        utterance.dispatchEvent(new Event("end"));
      },
    };
    vi.stubGlobal("window", { speechSynthesis });
    vi.stubGlobal("SpeechSynthesisUtterance", Utterance);
    const started = vi.fn();
    const signal = new AbortController().signal;
    await expect(speakOnDevice("**Hello**", signal, started)).resolves.toBe(true);
    expect(started).toHaveBeenCalledTimes(1);
    expect(spoken.map((item) => [item.text, item.voice])).toEqual([["Hello", local]]);
  });

  it("does nothing in a browser without voices", async () => {
    vi.stubGlobal("window", {});
    const signal = new AbortController().signal;
    await expect(speakOnDevice("Hello", signal, () => undefined)).resolves.toBe(false);
  });
});

describe("messages", () => {
  it("has a text for every code of the voice pages", async () => {
    const catalog = (await import("../src/i18n/en.json")).default.errors as Record<string, string>;
    const t = ((key: string) => catalog[key.replace("errors.", "")] ?? key) as never;
    for (const code of ["MIC_DENIED", "VOICE_UNAVAILABLE", "VOICE_NOT_ON_DEVICE", "NOTHING_HEARD"]) {
      expect(catalog[code]).toBeDefined();
      expect(errorText(t, new ApiError(0, code, "", ""))).toBeTruthy();
    }
  });
});
