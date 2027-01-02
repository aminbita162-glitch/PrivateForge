/** Message list (Phase 8 D3): the active path of the message tree, markdown
 * rendering, usage per message, branch navigation, edit and regenerate. */

import { useState, type JSX } from "react";
import { useTranslation } from "react-i18next";
import type { MessageItem } from "../../lib/api/schema.js";
import { siblingsOf } from "../../lib/branches.js";
import { Markdown } from "../../components/Markdown.js";
import { AnswerText } from "./AnswerText.js";
import { ReadAloudButton } from "./ReadAloudButton.js";

export interface MessageListProps {
  /** The active path. */
  messages: MessageItem[];
  /** The whole tree: branches live outside the active path. */
  allMessages: MessageItem[];
  activeLeafId: string | null;
  busy: boolean;
  streamingContent: string | null;
  onBranch: (messageId: string) => void;
  onEdit: (message: MessageItem, next: string) => void;
  onRegenerate: (message: MessageItem) => void;
}

export function MessageList({
  messages,
  allMessages,
  activeLeafId,
  busy,
  streamingContent,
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
        const versions = siblingsOf(allMessages, message);
        const position = versions.findIndex((version) => version.id === message.id) + 1;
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
              {versions.length > 1 && (
                <span className="branch-nav">
                  <button
                    type="button"
                    className="icon"
                    title={t("chat.branch")}
                    disabled={busy}
                    onClick={() => {
                      onBranch(message.id);
                    }}
                  >
                    {t("chat.branchOf", { index: position, total: versions.length })}
                  </button>
                </span>
              )}
            </header>
            {message.role === "user" && isEditing ? (
              <div className="edit-box">
                <textarea
                  dir="auto"
                  aria-label={t("chat.edit")}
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
            ) : message.role === "assistant" ? (
              <AnswerText content={message.content} />
            ) : (
              <Markdown source={message.content} />
            )}
            {message.attachments > 0 && (
              <p>
                <span className="badge" data-testid="attached">
                  {t("files.attached", { number: message.attachments })}
                </span>
              </p>
            )}
            {message.role === "user" && !isEditing && !busy && (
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
            {message.id === activeLeafId && message.role === "assistant" && !busy && (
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
            {message.content.length > 0 && !isEditing && <ReadAloudButton message={message} />}
            {usage !== null && <footer className="usage">{usage}</footer>}
          </article>
        );
      })}
      {streamingContent !== null && (
        <article className="message assistant streaming">
          <header>
            <span className="role">{t("chat.assistant")}</span>
          </header>
          <AnswerText content={streamingContent} />
        </article>
      )}
    </div>
  );
}
