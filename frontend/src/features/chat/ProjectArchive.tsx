import { useState, type JSX } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useAction } from "../../hooks/useAction.js";
import * as api from "../../lib/api/endpoints.js";
import type { FileItem, FilesReply, MessageItem } from "../../lib/api/schema.js";
import { errorText } from "../../lib/errors.js";
import { saveFile, stateOf } from "../../lib/files.js";

const REFRESH_MS = 2500;

function ArchivedItem({ file }: { file: FileItem }): JSX.Element {
  const { t } = useTranslation();
  const { busy, error, run } = useAction();
  const name = file.original_name ?? file.id;
  return (
    <li>
      <bdi>{name}</bdi>{" "}
      <span className="badge">{t(`files.state.${stateOf(file)}`)}</span>{" "}
      <button
        type="button"
        disabled={busy || file.scan_status !== "CLEAN"}
        onClick={() => {
          run(() => saveFile(file.id, name));
        }}
      >
        {t("projects.archiveDownload")}
      </button>
      {error !== null && <p role="alert" className="error">{error}</p>}
    </li>
  );
}

interface ProjectArchiveProps {
  projectId: string;
  conversationId: string;
  messages: MessageItem[];
}

export function ProjectArchive({
  projectId,
  conversationId,
  messages,
}: ProjectArchiveProps): JSX.Element {
  const { t } = useTranslation();
  const client = useQueryClient();
  const { busy, error, run } = useAction();
  const [open, setOpen] = useState(false);
  const archiveKey = ["project-archive", projectId];
  const archive = useQuery({
    queryKey: archiveKey,
    queryFn: () => api.projectArchive(projectId),
    enabled: open,
    refetchInterval: (query) =>
      query.state.data?.files.some((file) => file.parse_status === "PENDING") === true
        ? REFRESH_MS
        : false,
  });
  const conversationFiles = useQuery({
    queryKey: ["conversation-files", conversationId],
    queryFn: () => api.conversationFiles(conversationId),
    enabled: open,
    refetchInterval: REFRESH_MS,
  });
  const files = archive.data?.files ?? [];
  const saved = new Set(files.map((file) => file.archive_source_id));
  const outputs = messages.filter((message) =>
    message.role === "assistant" && message.content.length > 0 &&
    ["COMPLETED", "PARTIAL", "CANCELLED", "FAILED"].includes(message.status),
  );

  const save = (source: { file_id: string } | { message_id: string }): void => {
    run(async () => {
      const file = await api.saveArchiveItem(projectId, conversationId, source);
      client.setQueryData<FilesReply>(archiveKey, (before) => ({
        files: [file, ...(before?.files ?? []).filter((item) => item.id !== file.id)],
      }));
      void client.invalidateQueries({ queryKey: archiveKey });
      void client.invalidateQueries({ queryKey: ["data-usage"] });
    });
  };

  return (
    <details
      className="project-archive"
      onToggle={(event) => {
        setOpen(event.currentTarget.open);
      }}
    >
      <summary>{t("projects.archive")}</summary>
      {open && (
        <>
          <h2>{t("projects.archiveFromChat")}</h2>
          {conversationFiles.isPending && <p>{t("common.loading")}</p>}
          {conversationFiles.isError && (
            <p role="alert" className="error">{errorText(t, conversationFiles.error)}</p>
          )}
          <ul aria-label={t("projects.archiveFromChat")}>
            {(conversationFiles.data?.files ?? []).map((file) => (
              <li key={file.id}>
                <bdi>{file.original_name ?? file.id}</bdi>{" "}
                <button
                  type="button"
                  disabled={busy || saved.has(file.id) || file.scan_status !== "CLEAN"}
                  onClick={() => {
                    save({ file_id: file.id });
                  }}
                >
                  {t(saved.has(file.id) ? "projects.archiveSaved" : "projects.archiveSave")}
                </button>
              </li>
            ))}
            {outputs.map((message, index) => (
              <li key={message.id}>
                <span>{t("projects.archiveResponse", { number: index + 1 })}</span>{" "}
                <button
                  type="button"
                  disabled={busy || saved.has(message.id)}
                  onClick={() => {
                    save({ message_id: message.id });
                  }}
                >
                  {t(saved.has(message.id) ? "projects.archiveSaved" : "projects.archiveSave")}
                </button>
              </li>
            ))}
          </ul>
          {error !== null && <p role="alert" className="error">{error}</p>}
          <h2>{t("projects.archiveItems")}</h2>
          {archive.isPending && <p>{t("common.loading")}</p>}
          {archive.isError && <p role="alert" className="error">{errorText(t, archive.error)}</p>}
          {archive.isSuccess && files.length === 0 && <p>{t("projects.archiveEmpty")}</p>}
          <ul aria-label={t("projects.archiveItems")}>
            {files.map((file) => <ArchivedItem key={file.id} file={file} />)}
          </ul>
        </>
      )}
    </details>
  );
}
