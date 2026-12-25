/** Reading a message aloud (Phase 14 D4): one message at a time in the whole window. */

import { create } from "zustand";
import { ApiError } from "../../lib/api/client.js";
import * as api from "../../lib/api/endpoints.js";
import { speakOnDevice } from "../../lib/voice/device.js";
import { play } from "../../lib/voice/player.js";

export interface Readable {
  id: string;
  content: string;
}

interface ReadAloudState {
  messageId: string | null;
  phase: "loading" | "playing";
  failed: { messageId: string; reason: unknown } | null;
  start: (message: Readable) => void;
  stop: () => void;
}

/** The server has no voice for this text, so a local voice of the device may read it. */
const DEVICE_CODES = ["VOICE_UNAVAILABLE", "VOICE_ON_DEVICE"];

let running: AbortController | null = null;

async function read(message: Readable, signal: AbortSignal, onStart: () => void): Promise<void> {
  // Made inside of the click, or the browser keeps it silent.
  const context = new AudioContext();
  const close = (): void => {
    if (context.state !== "closed") {
      void context.close();
    }
  };
  signal.addEventListener("abort", close);
  try {
    await play(context, await api.speak(message.id, signal), onStart);
  } catch (error) {
    if (signal.aborted) {
      return;
    }
    if (!(error instanceof ApiError)) {
      throw new ApiError(0, "NETWORK", "", "");
    }
    if (!DEVICE_CODES.includes(error.code)) {
      throw error;
    }
    if (!(await speakOnDevice(message.content, signal, onStart))) {
      throw new ApiError(0, "VOICE_NOT_ON_DEVICE", "", "");
    }
  } finally {
    close();
  }
}

export const useReadAloud = create<ReadAloudState>()((set, get) => ({
  messageId: null,
  phase: "loading",
  failed: null,
  start: (message) => {
    get().stop();
    const own = new AbortController();
    running = own;
    const mine = (change: Partial<ReadAloudState>): void => {
      if (running === own) {
        set(change);
      }
    };
    set({ messageId: message.id, phase: "loading", failed: null });
    read(message, own.signal, () => {
      mine({ phase: "playing" });
    }).then(
      () => {
        mine({ messageId: null });
      },
      (reason: unknown) => {
        mine({ messageId: null, failed: { messageId: message.id, reason } });
      },
    );
  },
  stop: () => {
    running?.abort();
    running = null;
    set({ messageId: null, failed: null });
  },
}));
