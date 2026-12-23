/** Message list (Phase 8 D3): the active path of the message tree, markdown
 * rendering, usage per message, branch navigation, edit and regenerate. */

import { useState, type JSX } from "react";
import { useTranslation } from "react-i18next";
import type { MessageItem } from "../../lib/api/schema.js";
import { Markdown } from "../../components/Markdown.js";

export interface MessageListProps {
  messages: MessageItem[];
  activeLeafId: string | null;
  streamingContent: string | null;
  streamingError: string | null;
  onBranch: (messageId: string) => void;
  onEdit: (message: MessageItem, next: string) => void;
  onRegenerate: (message: MessageItem) => void;
}

export function MessageList({
  messages,
  activeLeafId,
  streamingContent,
  streamingError,
  onBranch,
  onEdit,
  onRegenerate,
}: MessageListProps): JSX.Element {
  const { t } = useTranslation();
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);

  const usageLabel = (message: MessageItem): string | null => {
    if (message.role !== "assistant") {
      return null;
    }
    const parts: string[] = [];
    if (message.tokens_in !== null || message.tokens_out !== null) {
      parts.push(
        t("chat.usage", {
          tokensIn: message.tokens_in ?? 0,
          tokensOut: message.tokens_out ?? 0,
        }),
      );
    }
    if (message.cost_usd !== null) {
      parts.push(t("chat.cost", { cost: message.cost_usd }));
    }
    return parts.length === 0 ? null : parts.join(" · ");
  };

  return (
    <div className="message-list" role="log" aria-live="polite">
      {messages.map((message) => {
        const siblings = messages.filter((m) => {
          return m.parent_id === message.parent_id && m.id !== message.id;
        });
        const branchTotal = siblings.length + 1;
        const usage = usageLabel(message);
        const isEditing = editing?.id === message.id;
        return (
          <article
            key={message.id}
            className={`message ${message.role}`}
            data-message-id={message.id}
          >
            <header>
              <span className="role">
                {message.role === "assistant" ? t("chat.assistant") : t("chat.you")}
              </span>
              {branchTotal > 1 && (
                <span className="branch-nav">
                  <button
                    type="button"
                    className="icon"
                    aria-label={t("chat.branch")}
                    onClick={() => {
                      onBranch(message.id);
                    }}
                  >
                    {t("chat.branchOf", { index: message.branch_index + 1, total: branchTotal })}
                  </button>
                </span>
              )}
            </header>
            {message.role === "user" && isEditing ? (
              <div className="edit-box">
                <textarea
                  value={editing.text}
                  onChange={(event) => {
                    setEditing({ id: message.id, text: event.target.value });
                  }}
                />
                <button
                  type="button"
                  className="primary"
                  onClick={() => {
                    if (editing.text.trim().length > 0) {
                      onEdit(message, editing.text);
                    }
                    setEditing(null);
                  }}
                >
                  {t("common.save")}
                </button>
                <button
                  type="button"
                  className="secondary"
                  onClick={() => {
                    setEditing(null);
                  }}
                >
                  {t("common.cancel")}
                </button>
              </div>
            ) : (
              <Markdown source={message.content} />
            )}
            {message.id === activeLeafId && message.role === "user" && !isEditing && (
              <button
                type="button"
                className="icon"
                onClick={() => {
                  setEditing({ id: message.id, text: message.content });
                }}
              >
                {t("chat.edit")}
              </button>
            )}
            {message.id === activeLeafId && message.role === "assistant" && (
              <button
                type="button"
                className="icon"
                onClick={() => {
                  onRegenerate(message);
                }}
              >
                {t("chat.regenerate")}
              </button>
            )}
            {usage !== null && <footer className="usage">{usage}</footer>}
          </article>
        );
      })}
      {streamingContent !== null && (
        <article className="message assistant streaming">
          <header>
            <span className="role">{t("chat.assistant")}</span>
          </header>
          <Markdown source={streamingContent} />
          {streamingError !== null && (
            <p className="error" role="alert">
              {t("chat.streamError", { code: streamingError })}
            </p>
          )}
        </article>
      )}
    </div>
  );
}