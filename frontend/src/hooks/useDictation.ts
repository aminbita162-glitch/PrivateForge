/** Dictation (Phase 14 D4): record, send to the own server, hand the text to the composer. */

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../lib/api/client.js";
import * as api from "../lib/api/endpoints.js";
import type { DictationLanguage } from "../lib/storage.js";
import { MAX_RECORDING_MS, startRecording, type Recording } from "../lib/voice/recording.js";

export type DictationState = "idle" | "recording" | "sending";

interface Session {
  recording: Recording | null;
  timer: number;
  abort: AbortController;
}

export interface UseDictationResult {
  state: DictationState;
  error: unknown;
  start: () => void;
  /** Ends the recording and sends it. */
  finish: () => void;
}

export function useDictation(
  language: DictationLanguage,
  onText: (text: string) => void,
): UseDictationResult {
  const [state, setState] = useState<DictationState>("idle");
  const [error, setError] = useState<unknown>(null);
  const session = useRef<Session | null>(null);

  const drop = useCallback((): void => {
    const own = session.current;
    session.current = null;
    if (own !== null) {
      window.clearTimeout(own.timer);
      own.abort.abort();
      own.recording?.cancel();
    }
  }, []);
  // Leaving the page ends the recording; nothing of it is sent.
  useEffect(() => drop, [drop]);

  const end = (own: Session, reason: unknown = null): void => {
    if (session.current === own) {
      session.current = null;
      setState("idle");
      setError(reason);
    }
  };

  const finish = (): void => {
    const own = session.current;
    if (own === null || state === "sending") {
      return;
    }
    if (own.recording === null) {
      // Let go before the browser gave the microphone: there is nothing to send.
      drop();
      setState("idle");
      return;
    }
    window.clearTimeout(own.timer);
    setState("sending");
    own.recording
      .stop()
      .then((audio) => api.transcribe(audio, language, own.abort.signal))
      .then(
        ({ text }) => {
          const heard = text.trim();
          if (session.current === own && heard.length > 0) {
            onText(heard);
          }
          end(own, heard.length > 0 ? null : new ApiError(0, "NOTHING_HEARD", "", ""));
        },
        (reason: unknown) => {
          end(own, reason);
        },
      );
  };
  const latest = useRef(finish);
  latest.current = finish;

  const start = (): void => {
    if (session.current !== null) {
      return;
    }
    const own: Session = { recording: null, timer: 0, abort: new AbortController() };
    session.current = own;
    setError(null);
    setState("recording");
    startRecording().then(
      (recording) => {
        if (session.current !== own) {
          recording.cancel();
          return;
        }
        own.recording = recording;
        own.timer = window.setTimeout(() => {
          latest.current();
        }, MAX_RECORDING_MS);
      },
      (reason: unknown) => {
        end(own, reason);
      },
    );
  };

  return { state, error, start, finish };
}
