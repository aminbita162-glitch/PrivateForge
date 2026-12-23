/** Chat page (Phase 8 D3): sidebar + model picker + composer + streaming
 * message list with stop, regenerate, edit and branch navigation. */

import { useCallback, useEffect, useMemo, useState, type FormEvent, type JSX } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import * as api from "../../lib/api/endpoints.js";
import { activePath, nextBranchLeaf } from "../../lib/branches.js";
import { usePrefs } from "../../app/stores.js";
import { useMessageStream } from "../../hooks/useMessageStream.js";
import { focusSidebarSearch, useShortcuts } from "../../hooks/useShortcuts.js";
import { Sidebar } from "./Sidebar.js";
import { MessageList } from "./MessageList.js";
import { PreviewDrawer } from "./PreviewDrawer.js";
import { PrivacyBanner } from "./PrivacyBanner.js";
import { SensitivitySwitch, type Level } from "./SensitivitySwitch.js";

export function sensitivityClass(sensitivity: string): string {
  if (sensitivity === "PUBLIC") {
    return "green";
  }
  if (sensitivity === "LOCAL_ONLY") {
    return "red";
  }
  return "yellow";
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

  const invalidateTree = useCallback(async (): Promise<void> => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["tree", conversationId] }),
      queryClient.invalidateQueries({ queryKey: ["conversations"] }),
    ]);
  }, [queryClient, conversationId]);

  const stream = useMessageStream();
  const busy = stream.state.active;
  const liveId = stream.state.conversationId === conversationId ? stream.state.messageId : null;

  const { stop: abortStream } = stream;
  const stop = useCallback((): void => {
    if (!busy) {
      return;
    }
    abortStream();
    if (liveId !== null) {
      void api.cancelMessage(liveId).then(invalidateTree);
    }
  }, [busy, abortStream, liveId, invalidateTree]);
  useShortcuts({ onSearchFocus: focusSidebarSearch, onStop: stop });

  // The live message is rendered from the stream until the tree holds its final text.
  const allMessages = useMemo(() => tree.data?.messages ?? [], [tree.data]);
  const messages = useMemo(() => {
    return activePath(allMessages, tree.data?.active_leaf_id ?? null).filter((message) => {
      return message.id !== liveId;
    });
  }, [allMessages, tree.data, liveId]);

  const conversation = (conversations.data?.conversations ?? []).find((c) => {
    return c.id === conversationId;
  });

  const [draft, setDraft] = useState("");
  const [previewing, setPreviewing] = useState(false);
  const lastMessage = messages.at(-1);
  const report = stream.state.conversationId === conversationId ? stream.state.report : null;

  const run = async (body: Record<string, unknown>): Promise<void> => {
    if (conversationId === null || busy) {
      return;
    }
    const messageId = await stream.start(conversationId, body, () => void invalidateTree());
    await invalidateTree();
    stream.settle(messageId);
  };

  const send = async (): Promise<void> => {
    if (draft.trim().length === 0 || busy) {
      return;
    }
    const content = draft;
    setDraft("");
    await run({ content });
  };

  const onBranch = (messageId: string): void => {
    const leaf = nextBranchLeaf(allMessages, messageId);
    if (conversationId !== null && leaf !== null) {
      void api.patchConversation(conversationId, { active_leaf_id: leaf }).then(invalidateTree);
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

  const onRaise = (sensitivity: Level): void => {
    if (conversationId === null) {
      return;
    }
    void api.patchConversation(conversationId, { sensitivity }).then(() => {
      setPreviewing(false);
      return queryClient.invalidateQueries({ queryKey: ["conversations"] });
    });
  };

  const onSubmit = (event: FormEvent): void => {
    event.preventDefault();
    void send();
  };

  const enabledModels = (models.data?.models ?? []).filter((m) => {
    return m.is_enabled;
  });

  return (
    <div className="chat-layout">
      <Sidebar activeId={conversationId} defaultSensitivity={prefs.defaultSensitivity} />
      <main className="chat-main">
        <header className="chat-header">
          <h1 className="sr-only">{t("common.appName")}</h1>
          {conversation !== undefined && (
            <SensitivitySwitch
              value={conversation.sensitivity}
              className={`badge ${sensitivityClass(conversation.sensitivity)}`}
              disabled={busy}
              onRaise={onRaise}
            />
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
                {conversation.model_profile_id === null && (
                  <option value="">{t("chat.modelDefault")}</option>
                )}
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
            allMessages={allMessages}
            activeLeafId={tree.data?.active_leaf_id ?? null}
            busy={busy}
            streamingContent={liveId === null ? null : stream.state.content}
            onBranch={onBranch}
            onEdit={(message, content) => void run({ content, parent_id: message.parent_id })}
            onRegenerate={() => void run({ content: "", regenerate: true })}
          />
        )}
        {report !== null && <PrivacyBanner report={report} />}
        {stream.state.errorCode !== null && (
          <p className="error" role="alert">
            {t("chat.streamError", { code: stream.state.errorCode })}
          </p>
        )}
        {conversationId !== null && (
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
            {lastMessage !== undefined && !busy && (
              <button
                type="button"
                className="secondary"
                aria-expanded={previewing}
                onClick={() => {
                  setPreviewing(!previewing);
                }}
              >
                {t("privacy.preview")}
              </button>
            )}
            {busy ? (
              <button type="button" className="secondary" onClick={stop}>
                {t("chat.stop")}
              </button>
            ) : (
              <button type="submit" className="primary">
                {t("chat.send")}
              </button>
            )}
          </form>
        )}
      </main>
      {previewing && lastMessage !== undefined && !busy && (
        <PreviewDrawer
          key={lastMessage.id}
          messageId={lastMessage.id}
          onClose={() => {
            setPreviewing(false);
          }}
        />
      )}
    </div>
  );
}
