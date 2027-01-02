/** Chat page (Phase 8 D3): sidebar + model picker + composer + streaming
 * message list with stop, regenerate, edit and branch navigation. */

import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type JSX } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import * as api from "../../lib/api/endpoints.js";
import { activePath, nextBranchLeaf } from "../../lib/branches.js";
import { ApiError } from "../../lib/api/client.js";
import { useMessageStream } from "../../hooks/useMessageStream.js";
import { focusSidebarSearch, useShortcuts } from "../../hooks/useShortcuts.js";
import { Sidebar } from "./Sidebar.js";
import { useAttachments } from "../../hooks/useAttachments.js";
import { useProjects } from "../../hooks/useLibrary.js";
import { ReauthForm } from "../../components/ReauthForm.js";
import { ACCEPTED } from "../../lib/files.js";
import { navigate } from "../../lib/router.js";
import { ApprovalCard } from "./ApprovalCard.js";
import { allowedModes, Attachments, sendable, type ImageMode } from "./Attachments.js";
import { DictationButton } from "./DictationButton.js";
import { MessageList } from "./MessageList.js";
import { PreviewDrawer } from "./PreviewDrawer.js";
import { ProjectArchive } from "./ProjectArchive.js";
import { PrivacyBanner } from "./PrivacyBanner.js";
import { useReadAloud } from "./readAloud.js";
import { SensitivitySwitch, type Level } from "./SensitivitySwitch.js";
import { endTemporary, useTemporary } from "./temporary.js";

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

  const temporaryId = useTemporary((state) => state.id);
  const isTemporary = conversationId !== null && conversationId === temporaryId;
  // It is in no list, so it is asked for by its id.
  const temporary = useQuery({
    queryKey: ["conversations", temporaryId],
    queryFn: () => api.getConversation(temporaryId ?? ""),
    enabled: isTemporary,
  });
  const listed = (conversations.data?.conversations ?? []).find((c) => {
    return c.id === conversationId;
  });
  const conversation = isTemporary ? temporary.data : listed;
  const gone = tree.error instanceof ApiError && tree.error.status === 404;

  // Opened with messages from before: it goes on where it ended (Phase 18 C).
  const opened = useRef<string | null>(null);
  const [resumedId, setResumedId] = useState<string | null>(null);
  const stored = tree.data?.messages.length;
  useEffect(() => {
    if (conversationId === null) {
      opened.current = null;
    } else if (stored !== undefined && opened.current !== conversationId) {
      opened.current = conversationId;
      setResumedId(stored > 0 ? conversationId : null);
    }
  }, [conversationId, stored]);
  const projects = useProjects();

  const [draft, setDraft] = useState("");
  const [previewing, setPreviewing] = useState(false);
  const [purging, setPurging] = useState(false);
  const [imageMode, setImageMode] = useState<ImageMode>("ocr_text");
  const attachments = useAttachments(conversationId);
  const filesReady = sendable(attachments.items);
  const lastMessage = messages.at(-1);
  const report = stream.state.conversationId === conversationId ? stream.state.report : null;

  // Another conversation, or none: nobody reads on in the background.
  const stopReading = useReadAloud((state) => state.stop);
  useEffect(() => stopReading, [conversationId, stopReading]);

  const onDictated = (text: string): void => {
    setDraft((before) => (before.trim().length === 0 ? text : `${before.trimEnd()} ${text}`));
  };

  const run = async (body: Record<string, unknown>): Promise<void> => {
    if (conversationId === null || busy) {
      return;
    }
    // A question that is faster than the first answer of the tree is not one from before.
    opened.current = conversationId;
    const messageId = await stream.start(conversationId, body, () => void invalidateTree());
    await invalidateTree();
    stream.settle(messageId);
  };

  const send = async (): Promise<void> => {
    if (draft.trim().length === 0 || busy || !filesReady) {
      return;
    }
    const content = draft;
    const { items } = attachments;
    setDraft("");
    if (items.length === 0) {
      await run({ content });
      return;
    }
    const modes = allowedModes(items);
    attachments.clear();
    setImageMode("ocr_text");
    await run({
      content,
      attachments: items.map((item) => item.id),
      ...(items.some((item) => item.image) && {
        image_mode: modes.includes(imageMode) ? imageMode : modes[0],
      }),
    });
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

  const onProject = (projectId: string): void => {
    if (conversationId === null) {
      return;
    }
    const project_id = projectId === "" ? null : projectId;
    void api.patchConversation(conversationId, { project_id }).then(() => {
      return queryClient.invalidateQueries({ queryKey: ["conversations"] });
    });
  };

  const onEnd = async (): Promise<void> => {
    await endTemporary();
    navigate({ name: "chat", conversationId: null });
  };

  const onPurge = async (): Promise<void> => {
    if (conversationId === null) {
      return;
    }
    await api.purgeConversation(conversationId);
    setPurging(false);
    navigate({ name: "chat", conversationId: null });
    await queryClient.invalidateQueries({ queryKey: ["conversations"] });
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
      <Sidebar activeId={conversationId} />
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
          {listed !== undefined && !isTemporary && projects.length > 0 && (
            <label className="project-picker">
              {t("projects.one")}
              <select
                data-testid="project-picker"
                value={listed.project_id ?? ""}
                disabled={busy}
                onChange={(event) => {
                  onProject(event.target.value);
                }}
              >
                <option value="">{t("projects.none")}</option>
                {projects.map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {isTemporary && (
            <button type="button" className="secondary" onClick={() => void onEnd()}>
              {t("temporary.end")}
            </button>
          )}
          {conversation !== undefined && !isTemporary && !busy && (
            <button
              type="button"
              className="secondary"
              aria-expanded={purging}
              onClick={() => {
                setPurging(!purging);
              }}
            >
              {t("purge.open")}
            </button>
          )}
        </header>
        {isTemporary && (
          <p className="temporary-note" role="note" data-testid="temporary-note">
            {t("temporary.explain")}
          </p>
        )}
        {conversationId !== null && resumedId === conversationId && !isTemporary && !gone && (
          <p className="resumed-note" role="status" data-testid="resumed-note">
            {t("chat.resumed")}
          </p>
        )}
        {purging && conversation !== undefined && !isTemporary && (
          <section className="purge" aria-label={t("purge.open")}>
            <p>{t("purge.explain")}</p>
            <ReauthForm
              scope="purge"
              action={onPurge}
              onCancel={() => {
                setPurging(false);
              }}
            />
          </section>
        )}
        {conversationId === null ? (
          <p className="empty">
            {t("chat.empty")} <span className="hint">{t("chat.emptyHint")}</span>
          </p>
        ) : gone ? (
          <p className="empty" role="status">
            {t("chat.gone")}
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
        {conversationId !== null && listed?.project_id != null && !gone && (
          <ProjectArchive
            key={conversationId}
            projectId={listed.project_id}
            conversationId={conversationId}
            messages={messages}
          />
        )}
        {report !== null && <PrivacyBanner report={report} />}
        {liveId !== null &&
          stream.state.approvals.map((id) => <ApprovalCard key={id} approvalId={id} />)}
        {stream.state.errorCode !== null && (
          <p className="error" role="alert">
            {t("chat.streamError", { code: stream.state.errorCode })}
          </p>
        )}
        {attachments.items.length > 0 && (
          <Attachments
            items={attachments.items}
            mode={imageMode}
            onMode={setImageMode}
            onRemove={attachments.remove}
          />
        )}
        {conversationId !== null && !gone && (
          <form
            className="composer"
            onSubmit={onSubmit}
            onDragOver={(event) => {
              event.preventDefault();
            }}
            onDrop={(event) => {
              event.preventDefault();
              attachments.add(event.dataTransfer.files);
            }}
          >
            <label className="file-picker secondary">
              {t("files.attach")}
              <input
                type="file"
                className="sr-only"
                multiple
                accept={ACCEPTED}
                onChange={(event) => {
                  attachments.add(event.target.files ?? []);
                  event.target.value = "";
                }}
              />
            </label>
            <textarea
              dir="auto"
              value={draft}
              placeholder={t("chat.composer")}
              aria-label={t("chat.composerA11y")}
              onChange={(event) => {
                setDraft(event.target.value);
              }}
              onPaste={(event) => {
                if (event.clipboardData.files.length > 0) {
                  event.preventDefault();
                  attachments.add(event.clipboardData.files);
                }
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault();
                  void send();
                }
              }}
            />
            <DictationButton key={conversationId} onText={onDictated} />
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
              <button type="submit" className="primary" disabled={!filesReady}>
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
