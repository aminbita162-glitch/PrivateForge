/** Documents (Phase 13 D9): the library that questions are answered from. */

import type { JSX } from "react";
import { useTranslation } from "react-i18next";
import { useDocuments, useProjects } from "../../hooks/useLibrary.js";
import { ACCEPTED_DOCUMENTS } from "../../lib/files.js";
import { DocumentTable } from "./DocumentTable.js";
import { UploadButton } from "./UploadButton.js";

export function DocumentsPage(): JSX.Element {
  const { t } = useTranslation();
  const documents = useDocuments();
  const projects = useProjects();
  const names = new Map(projects.map((project) => [project.id, project.name]));
  return (
    <main className="library-page">
      <h1>{t("documents.title")}</h1>
      <p className="hint">{t("documents.hint")}</p>
      <UploadButton label={t("documents.add")} accept={ACCEPTED_DOCUMENTS} path="/documents" />
      <DocumentTable documents={documents} projects={names} />
    </main>
  );
}
