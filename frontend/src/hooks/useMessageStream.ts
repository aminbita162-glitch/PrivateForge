/** Message stream hook (Phase 8 D3): drives lib/sse/stream.ts for one
 * conversation: live token rendering, Stop, and the Last-Event-ID resume. */

import { useCallback, useRef, useState } from "react";
import { messageStream } from "../lib/sse/stream.js";

export interface StreamState {
  active: boolean;
  messageId: string | null;
  content: string;
  errorCode: string | null;
  ended: boolean;
}

const INITIAL: StreamState = {
  active: false,
  messageId: null,
  content: "",
  errorCode: null,
  ended: false,
};

export interface UseMessageStreamResult {
  state: StreamState;
  start: (conversationId: string, body: Record<string, unknown>) => Promise<void>;
  stop: () => void;
  reset: () => void;
}

export function useMessageStream(
  onFinished?: (messageId: string) => void,
): UseMessageStreamResult {
  const [state, setState] = useState<StreamState>(INITIAL);
  const controllerRef = useRef<AbortController | null>(null);

  const reset = useCallback((): void => {
    setState(INITIAL);
  }, []);

  const stop = useCallback((): void => {
    controllerRef.current?.abort();
    controllerRef.current = null;
    setState((prev) => ({ ...prev, active: false }));
  }, []);

  const start = useCallback(
    async (conversationId: string, body: Record<string, unknown>): Promise<void> => {
      controllerRef.current?.abort();
      const controller = new AbortController();
      controllerRef.current = controller;
      let current: StreamState = { ...INITIAL, active: true };
      setState(current);
      const stream = messageStream({
        startUrl: `/api/v1/conversations/${conversationId}/messages`,
        resumeUrl: (messageId) => `/api/v1/messages/${messageId}/resume`,
        body,
        signal: controller.signal,
      });
      try {
        for await (const event of stream) {
          if (event.kind === "start") {
            current = { ...current, messageId: event.messageId };
          } else if (event.kind === "token") {
            current = { ...current, content: current.content + event.delta };
          } else if (event.kind === "error") {
            current = { ...current, errorCode: event.code };
          } else if (event.kind === "end") {
            current = { ...current, ended: true, active: false };
          }
          setState(current);
        }
      } finally {
        controllerRef.current = null;
      }
      current = { ...current, active: false };
      setState(current);
      if (current.ended && current.messageId !== null) {
        onFinished?.(current.messageId);
      }
    },
    [onFinished],
  );

  return { state, start, stop, reset };
}