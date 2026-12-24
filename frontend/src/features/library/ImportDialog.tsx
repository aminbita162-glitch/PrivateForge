/** Import of a repository as a zip archive (Phase 13 D6). */

import { useEffect, useRef, type JSX } from "react";
import { useTranslation } from "react-i18next";
import { UploadButton } from "./UploadButton.js";

export interface ImportDialogProps {
  projectId: string;
  onClose: () => void;
}

export function ImportDialog({ projectId, onClose }: ImportDialogProps): JSX.Element {
  const { t } = useTranslation();
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  return (
    <dialog ref={dialog} className="import-dialog" aria-labelledby="import-title" onClose={onClose}>
      <h2 id="import-title">{t("projects.importTitle")}</h2>
      <p>{t("projects.importHint")}</p>
      <p className="hint">{t("projects.importLimits")}</p>
      <UploadButton
        label={t("projects.importChoose")}
        accept=".zip"
        path={`/projects/${projectId}/import`}
        onDone={onClose}
      />
      <button type="button" className="secondary" onClick={onClose}>
        {t("common.close")}
      </button>
    </dialog>
  );
}
