/** Chat sidebar (Phase 8 D3): conversation list with search, pin, archive. */

import { useState, type FormEvent, type JSX } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import * as api from "../../lib/api/endpoints.js";
import type { ConversationItem } from "../../lib/api/schema.js";
import { useAction } from "../../hooks/useAction.js";
import { navigate } from "../../lib/router.js";
import { startTemporary, useTemporary } from "./temporary.js";

export interface SidebarProps {
  activeId: string | null;
  defaultSensitivity: string;
}

export function Sidebar({ activeId, defaultSensitivity }: SidebarProps): JSX.Element {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);

  const list = useQuery({
    queryKey: ["conversations"],
    queryFn: api.conversations,
  });
  const hits = useQuery({
    queryKey: ["search", query],
    queryFn: () => {
      return api.search(query);
    },
    enabled: searching && query.trim().length >= 2,
  });

  const invalidate = (): void => {
    void queryClient.invalidateQueries({ queryKey: ["conversations"] });
  };

  const onSearch = (event: FormEvent): void => {
    event.preventDefault();
    if (query.trim().length >= 2) {
      setSearching(true);
      void hits.refetch();
    }
  };

  const newChat = async (): Promise<void> => {
    const created = await api.createConversation({ sensitivity: defaultSensitivity });
    invalidate();
    navigate({ name: "chat", conversationId: created.id });
  };

  const temporaryId = useTemporary((state) => state.id);
  const temporary = useAction();
  const newTemporary = (): void => {
    temporary.run(async () => {
      navigate({ name: "chat", conversationId: await startTemporary(defaultSensitivity) });
    });
  };

  const conversations = list.data?.conversations ?? [];
  const pinned = conversations.filter((c) => {
    return c.pinned && !c.archived;
  });
  const others = conversations.filter((c) => {
    return !c.pinned && !c.archived;
  });

  const archived = conversations.filter((c) => {
    return c.archived;
  });

  const item = (conversation: ConversationItem): JSX.Element => {
    return (
      <li key={conversation.id}>
        <button
          type="button"
          className={conversation.id === activeId ? "conversation active" : "conversation"}
          onClick={() => {
            navigate({ name: "chat", conversationId: conversation.id });
          }}
        >
          {conversation.title ?? conversation.id}
        </button>
        <button
          type="button"
          className="icon"
          aria-label={conversation.pinned ? t("chat.unpin") : t("chat.pin")}
          onClick={() => {
            void api
              .patchConversation(conversation.id, { pinned: !conversation.pinned })
              .then(invalidate);
          }}
        >
          {conversation.pinned ? "★" : "☆"}
        </button>
        <button
          type="button"
          className="icon"
          aria-label={conversation.archived ? t("chat.unarchive") : t("chat.archive")}
          onClick={() => {
            void api
              .patchConversation(conversation.id, { archived: !conversation.archived })
              .then(invalidate);
          }}
        >
          {conversation.archived ? t("chat.unarchive") : t("chat.archive")}
        </button>
      </li>
    );
  };

  return (
    <nav className="sidebar" aria-label={t("chat.search")}>
      <button type="button" className="primary" onClick={() => void newChat()}>
        {t("chat.newChat")}
      </button>
      <button type="button" disabled={temporary.busy} onClick={newTemporary}>
        {t("temporary.start")}
      </button>
      {temporary.error !== null && (
        <p className="error" role="alert">
          {temporary.error}
        </p>
      )}
      {temporaryId !== null && (
        <button
          type="button"
          className={temporaryId === activeId ? "conversation active" : "conversation"}
          onClick={() => {
            navigate({ name: "chat", conversationId: temporaryId });
          }}
        >
          {t("temporary.title")}
        </button>
      )}
      <form onSubmit={onSearch}>
        <input
          type="search"
          name="q"
          data-sidebar-search=""
          value={query}
          placeholder={t("chat.search")}
          onChange={(event) => {
            setQuery(event.target.value);
            setSearching(false);
          }}
        />
      </form>
      {searching && (hits.data?.hits.length ?? 0) > 0 && (
        <ul className="search-hits">
          {hits.data?.hits.map((hit) => (
            <li key={`${hit.conversation_id}-${hit.message_id ?? "c"}`}>
              <button
                type="button"
                onClick={() => {
                  setSearching(false);
                  navigate({ name: "chat", conversationId: hit.conversation_id });
                }}
              >
                <span className="title">{hit.title ?? hit.conversation_id}</span>
                <span className="snippet">{hit.snippet}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {searching && (hits.data?.hits.length ?? 0) === 0 && hits.isSuccess && (
        <p className="hint">{t("chat.searchEmpty")}</p>
      )}
      {conversations.length > 0 && (
        <>
          {pinned.length > 0 && (
            <section>
              <h2>{t("chat.pinnedSection")}</h2>
              <ul>{pinned.map(item)}</ul>
            </section>
          )}
          {others.length > 0 && (
            <section>
              <h2>{t("chat.othersSection")}</h2>
              <ul>{others.map(item)}</ul>
            </section>
          )}
          {archived.length > 0 && (
            <details className="archived">
              <summary>{t("chat.archivedSection")}</summary>
              <ul>{archived.map(item)}</ul>
            </details>
          )}
        </>
      )}
    </nav>
  );
}
