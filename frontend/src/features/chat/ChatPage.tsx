/** Chat page (Phase 8 D3): sidebar + model picker + composer + streaming
 * message list with stop, regenerate, edit and branch navigation. */

import { useCallback, useEffect, useMemo, useState, type FormEvent, type JSX } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import * as api from "../../lib/api/endpoints.js";
import type { MessageItem } from "../../lib/api/schema.js";
import { usePrefs } from "../../app/stores.js";
import { useMessageStream } from "../../hooks/useMessageStream.js";
import { focusSidebarSearch, useShortcuts } from "../../hooks/useShortcuts.js";
import { Sidebar } from "./Sidebar.js";
import { MessageList } from "./MessageList.js";

export function sensitivityClass(sensitivity: string): string {
  if (sensitivity === "PUBLIC") {
    return "green";
  }
  if (sensitivity === "LOCAL_ONLY") {
    return "red";
  }
  return "yellow";
}

/** Active path: the chain from the active leaf up to the root, in order. */
export function activePath(
  messages: MessageItem[],
  activeLeafId: string | null,
): MessageItem[] {
  if (activeLeafId === null) {
    return [];
  }
  const byId = new Map<string, MessageItem>();
  for (const message of messages) {
    byId.set(message.id, message);
  }
  const path: MessageItem[] = [];
  let cursor: string | null = activeLeafId;
  while (cursor !== null) {
    const message = byId.get(cursor);
    if (message === undefined) {
      return path;
    }
    path.push(message);
    cursor = message.parent_id;
  }
  return path.reverse();
}

export function ChatPage(): JSX.Element {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { prefs } = usePrefs();
  const [conversationId, setConversationId] = useState<string | null>(null);

  useEffect(() => {
    const sync = (): void => {
      const route = window.location.pathname;
      if (route.startsWith("/chat/")) {
        setConversationId(route.slice("/chat/".length));
      } else {
        setConversationId(null);
      }
    };
    sync();
    window.addEventListener("popstate", sync);
    return () => {
      window.removeEventListener("popstate", sync);
    };
  }, []);

  const conversations = useQuery({ queryKey: ["conversations"], queryFn: api.conversations });
  const models = useQuery({ queryKey: ["models"], queryFn: api.models });
  const tree = useQuery({
    queryKey: ["tree", conversationId],
    queryFn: () => {
      return api.conversationTree(conversationId ?? "");
    },
    enabled: conversationId !== null,
  });

  const invalidateTree = useCallback((): void => {
    void queryClient.invalidateQueries({ queryKey: ["tree", conversationId] });
    void queryClient.invalidateQueries({ queryKey: ["conversations"] });
  }, [queryClient, conversationId]);

  const stream = useMessageStream(invalidateTree);
  useShortcuts({ onSearchFocus: focusSidebarSearch, onStop: stream.stop });

  const messages = useMemo(() => {
    const all = tree.data?.messages ?? [];
    return activePath(all, tree.data?.active_leaf_id ?? null);
  }, [tree.data]);

  const conversation = (conversations.data?.conversations ?? []).find((c) => {
    return c.id === conversationId;
  });

  const [draft, setDraft] = useState("");

  const send = async (): Promise<void> => {
    if (conversationId === null || draft.trim().length === 0 || stream.state.active) {
      return;
    }
    const content = draft;
    setDraft("");
    await stream.start(conversationId, { content });
    invalidateTree();
  };

  const regenerate = async (): Promise<void> => {
    if (conversationId === null || stream.state.active) {
      return;
    }
    stream.reset();
    await stream.start(conversationId, { content: "", regenerate: true });
    invalidateTree();
  };

  const edit = async (message: MessageItem, next: string): Promise<void> => {
    if (conversationId === null || stream.state.active) {
      return;
    }
    stream.reset();
    await stream.start(conversationId, { content: next, parent_id: message.parent_id });
    invalidateTree();
  };

  const onBranch = (messageId: string): void => {
    if (conversationId === null) {
      return;
    }
    const all = tree.data?.messages ?? [];
    const message = all.find((m) => {
      return m.id === messageId;
    });
    if (message === undefined) {
      return;
    }
    const siblings = all.filter((m) => {
      return m.parent_id === message.parent_id;
    });
    const index = siblings.findIndex((m) => {
      return m.id === messageId;
    });
    const next = siblings[(index + 1) % siblings.length];
    if (next !== undefined) {
      void api.patchConversation(conversationId, { active_leaf_id: next.id }).then(() => {
        return queryClient.invalidateQueries({ queryKey: ["tree", conversationId] });
      });
    }
  };

  const onModel = (profileId: string): void => {
    if (conversationId === null) {
      return;
    }
    void api.patchConversation(conversationId, { model_profile_id: profileId }).then(() => {
      return queryClient.invalidateQueries({ queryKey: ["conversations"] });
    });
  };

  const stop = (): void => {
    stream.stop();
    const messageId = stream.state.messageId;
    if (messageId !== null) {
      void api.cancelMessage(messageId).then(invalidateTree);
    }
  };

  const onSubmit = (event: FormEvent): void => {
    event.preventDefault();
    void send();
  };

  const enabledModels = (models.data?.models ?? []).filter((m) => {
    return m.is_enabled;
  });
  const streaming = stream.state.messageId !== null && !stream.state.ended;

  return (
    <div className="chat-layout">
      <Sidebar activeId={conversationId} defaultSensitivity={prefs.defaultSensitivity} />
      <main className="chat-main">
        <header className="chat-header">
          <h1 className="sr-only">{t("common.appName")}</h1>
          {conversation !== undefined && (
            <span className={`badge ${sensitivityClass(conversation.sensitivity)}`}>
              {t(`chat.sensitivity${conversation.sensitivity === "PUBLIC" ? "Public" : conversation.sensitivity === "LOCAL_ONLY" ? "LocalOnly" : "Sensitive"}`)}
            </span>
          )}
          {conversation !== undefined && enabledModels.length > 0 && (
            <label className="model-picker">
              {t("chat.model")}
              <select
                data-testid="model-picker"
                value={conversation.model_profile_id ?? ""}
                onChange={(event) => {
                  onModel(event.target.value);
                }}
              >
                {enabledModels.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.display_name}
                  </option>
                ))}
              </select>
            </label>
          )}
        </header>
        {conversationId === null ? (
          <p className="empty">
            {t("chat.empty")} <span className="hint">{t("chat.emptyHint")}</span>
          </p>
        ) : (
          <MessageList
            messages={messages}
            activeLeafId={tree.data?.active_leaf_id ?? null}
            streamingContent={streaming ? stream.state.content : null}
            streamingError={streaming ? stream.state.errorCode : null}
            onBranch={onBranch}
            onEdit={(message, next) => void edit(message, next)}
            onRegenerate={() => void regenerate()}
          />
        )}
        {!streaming && stream.state.errorCode !== null && (
          <p className="error" role="alert">
            {t("chat.streamError", { code: stream.state.errorCode })}
          </p>
        )}
        <form className="composer" onSubmit={onSubmit}>
          <textarea
            dir="auto"
            value={draft}
            placeholder={t("chat.composer")}
            aria-label={t("chat.composerA11y")}
            onChange={(event) => {
              setDraft(event.target.value);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                void send();
              }
            }}
          />
          {stream.state.active ? (
            <button type="button" className="secondary" onClick={stop}>
              {t("chat.stop")}
            </button>
          ) : (
            <button type="submit" className="primary">
              {t("chat.send")}
            </button>
          )}
        </form>
      </main>
    </div>
  );
}