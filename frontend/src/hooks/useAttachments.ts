/** Files attached to the next question: upload, then ask for the state until it is final. */

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../lib/api/client.js";
import * as api from "../lib/api/endpoints.js";
import { isImage, MAX_ATTACHMENTS, stateOf, uploadFile, type FileState } from "../lib/files.js";

const POLL_MS = 1500;

export interface Attached {
  /** Local key; the file id exists only after the upload. */
  key: string;
  id: string | null;
  name: string;
  image: boolean;
  state: FileState;
  percent: number;
  errorCode: string | null;
}

export interface UseAttachmentsResult {
  items: Attached[];
  add: (files: Iterable<File>) => void;
  remove: (key: string) => void;
  /** Forget the list after sending; the files stay with the question. */
  clear: () => void;
}

export function useAttachments(conversationId: string | null): UseAttachmentsResult {
  const [items, setItems] = useState<Attached[]>([]);
  const current = useRef<Attached[]>([]);
  current.current = items;

  const change = useCallback((key: string, values: Partial<Attached>): void => {
    setItems((all) => all.map((item) => (item.key === key ? { ...item, ...values } : item)));
  }, []);

  // Files belong to one conversation, so another one starts with an empty list.
  useEffect(() => {
    setItems([]);
  }, [conversationId]);

  const add = useCallback(
    (files: Iterable<File>): void => {
      if (conversationId === null) {
        return;
      }
      const room = MAX_ATTACHMENTS - current.current.length;
      for (const file of [...files].slice(0, Math.max(room, 0))) {
        const key = crypto.randomUUID();
        const item: Attached = {
          key,
          id: null,
          name: file.name,
          image: isImage(file.type),
          state: "uploading",
          percent: 0,
          errorCode: null,
        };
        setItems((all) => [...all, item]);
        uploadFile(file, conversationId, (percent) => {
          change(key, { percent });
        }).then(
          (stored) => {
            change(key, { id: stored.id, image: isImage(stored.mime), state: stateOf(stored) });
          },
          (error: unknown) => {
            const errorCode = error instanceof ApiError ? error.code : "NETWORK";
            change(key, { state: "blocked", errorCode });
          },
        );
      }
    },
    [conversationId, change],
  );

  const waiting = items.some((item) => {
    return item.id !== null && (item.state === "scanning" || item.state === "reading");
  });
  useEffect(() => {
    if (!waiting) {
      return undefined;
    }
    const timer = window.setInterval(() => {
      for (const { key, id, state } of current.current) {
        if (id !== null && (state === "scanning" || state === "reading")) {
          void api.getFile(id).then(
            ({ file }) => {
              change(key, { state: stateOf(file) });
            },
            () => undefined, // A lost answer: the next round asks again.
          );
        }
      }
    }, POLL_MS);
    return () => {
      window.clearInterval(timer);
    };
  }, [waiting, change]);

  const remove = useCallback((key: string): void => {
    const item = current.current.find((other) => other.key === key);
    setItems((all) => all.filter((other) => other.key !== key));
    if (item !== undefined && item.id !== null) {
      void api.deleteFile(item.id).catch(() => undefined);
    }
  }, []);

  const clear = useCallback((): void => {
    setItems([]);
  }, []);

  return { items, add, remove, clear };
}
