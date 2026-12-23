/** Message stream hook (Phase 8 D3): drives lib/sse/stream.ts for one
 * conversation: live token rendering, Stop, and the Last-Event-ID resume. */

import { useCallback, useRef, useState } from "react";
import { messageStream } from "../lib/sse/stream.js";

export interface PrivacyReport {
  counts: Record<string, number>;
  secretsMasked: number;
}

export interface StreamState {
  active: boolean;
  conversationId: string | null;
  messageId: string | null;
  content: string;
  errorCode: string | null;
  /** What the gateway replaced in the latest request; stays until the next one. */
  report: PrivacyReport | null;
  /** Pictures that wait for a decision before anything is sent. */
  approvals: string[];
  ended: boolean;
}

const INITIAL: StreamState = {
  active: false,
  conversationId: null,
  messageId: null,
  content: "",
  errorCode: null,
  report: null,
  approvals: [],
  ended: false,
};

export interface UseMessageStreamResult {
  state: StreamState;
  /** Resolves with the id of the streamed message once the stream is over. */
  start: (
    conversationId: string,
    body: Record<string, unknown>,
    onStarted: () => void,
  ) => Promise<string | null>;
  stop: () => void;
  /** Drops the live copy of a finished message; the error code stays visible. */
  settle: (messageId: string | null) => void;
}

export function useMessageStream(): UseMessageStreamResult {
  const [state, setState] = useState<StreamState>(INITIAL);
  const controllerRef = useRef<AbortController | null>(null);

  const settle = useCallback((messageId: string | null): void => {
    setState((prev) => {
      return prev.active || prev.messageId !== messageId
        ? prev
        : {
            ...INITIAL,
            conversationId: prev.conversationId,
            errorCode: prev.errorCode,
            report: prev.report,
          };
    });
  }, []);

  const stop = useCallback((): void => {
    controllerRef.current?.abort();
    controllerRef.current = null;
    setState((prev) => ({ ...prev, active: false }));
  }, []);

  const start = useCallback(
    async (
      conversationId: string,
      body: Record<string, unknown>,
      onStarted: () => void,
    ): Promise<string | null> => {
      controllerRef.current?.abort();
      const controller = new AbortController();
      controllerRef.current = controller;
      let current: StreamState = { ...INITIAL, active: true, conversationId };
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
            onStarted();
          } else if (event.kind === "privacy") {
            current = {
              ...current,
              report: { counts: event.counts, secretsMasked: event.secretsMasked },
            };
          } else if (event.kind === "approval") {
            if (!current.approvals.includes(event.approvalId)) {
              current = { ...current, approvals: [...current.approvals, event.approvalId] };
            }
          } else if (event.kind === "token") {
            current = { ...current, approvals: [], content: current.content + event.delta };
          } else if (event.kind === "error") {
            current = { ...current, errorCode: event.code };
          } else if (event.kind === "end") {
            current = { ...current, approvals: [], ended: true, active: false };
          }
          setState(current);
        }
      } finally {
        controllerRef.current = null;
      }
      current = { ...current, active: false };
      setState(current);
      return current.messageId;
    },
    [],
  );

  return { state, start, stop, settle };
}
