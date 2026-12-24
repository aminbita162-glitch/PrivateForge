/** Documents with their state, what an import left out, and the way to delete them (D9). */

import { useState, type JSX } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useAction } from "../../hooks/useAction.js";
import * as api from "../../lib/api/endpoints.js";
import type { DocumentItem, ImportReport } from "../../lib/api/schema.js";

export const DOCUMENTS = ["documents"] as const;
const BADGE: Record<string, string> = { ready: "green", processing: "yellow", failed: "red" };

/** The worker is still busy with one of them, so the list has to be asked again. */
export function waiting(documents: readonly DocumentItem[]): boolean {
  return documents.some((item) => item.state === "processing");
}

export function Report({ report }: { report: ImportReport }): JSX.Element {
  const { t } = useTranslation();
  if (typeof report.refused === "string") {
    return (
      <p className="error">
        {t(`errors.${report.refused}`, { defaultValue: t("errors.other", { code: report.refused }) })}
      </p>
    );
  }
  const names = report.secret_files ?? [];
  const hidden = (report.secrets ?? 0) - names.length;
  return (
    <details>
      <summary>
        {t("documents.imported", { files: report.files ?? 0, skipped: report.skipped ?? 0 })}
      </summary>
      {names.length > 0 && (
        <>
          <p>{t("documents.secretFiles")}</p>
          <ul dir="ltr">
            {names.map((name) => (
              <li key={name}>
                <code>{name}</code>
              </li>
            ))}
            {hidden > 0 && <li>+{hidden}</li>}
          </ul>
        </>
      )}
      {(report.links ?? 0) > 0 && <p>{t("documents.links", { links: report.links })}</p>}
    </details>
  );
}

function Row({ item, project }: { item: DocumentItem; project: string | undefined }): JSX.Element {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { busy, error, run } = useAction();
  const [asking, setAsking] = useState(false);
  const remove = async (): Promise<void> => {
    await api.deleteDocument(item.id);
    await queryClient.invalidateQueries({ queryKey: DOCUMENTS });
  };
  return (
    <li className="library-row" data-testid="document" data-state={item.state}>
      <div>
        <bdi className="name">{item.title}</bdi>
        <span className={`badge ${BADGE[item.state] ?? "red"}`}>
          {t(`documents.state.${item.state}`)}
        </span>
        {project !== undefined && <span className="hint">{project}</span>}
        {item.state === "ready" && (
          <span className="hint">
            {t("documents.parts", { embedded: item.embedded, chunks: item.chunks })}
          </span>
        )}
      </div>
      {item.report !== null && <Report report={item.report} />}
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="actions">
        {asking ? (
          <>
            <span>{t("documents.confirmDelete")}</span>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                run(remove);
              }}
            >
              {t("common.confirm")}
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                setAsking(false);
              }}
            >
              {t("common.cancel")}
            </button>
          </>
        ) : (
          <button
            type="button"
            className="secondary"
            aria-label={t("documents.delete", { name: item.title })}
            onClick={() => {
              setAsking(true);
            }}
          >
            {t("common.delete")}
          </button>
        )}
      </div>
    </li>
  );
}

export interface DocumentTableProps {
  documents: readonly DocumentItem[];
  /** Names of projects by id; shown next to a document. */
  projects?: ReadonlyMap<string, string>;
}

export function DocumentTable({ documents, projects }: DocumentTableProps): JSX.Element {
  const { t } = useTranslation();
  if (documents.length === 0) {
    return <p className="hint">{t("documents.empty")}</p>;
  }
  return (
    <ul className="library">
      {documents.map((item) => (
        <Row key={item.id} item={item} project={projects?.get(item.project_id ?? "")} />
      ))}
    </ul>
  );
}
