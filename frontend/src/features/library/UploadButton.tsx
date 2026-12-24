/** Picks a file and sends it to the library, or as an archive to a project (D6, D9). */

import { useState, type JSX } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useAction } from "../../hooks/useAction.js";
import { uploadForm } from "../../lib/files.js";
import { DOCUMENTS } from "./DocumentTable.js";

export interface UploadButtonProps {
  label: string;
  accept: string;
  path: string;
  fields?: Record<string, string>;
  onDone?: () => void;
}

export function UploadButton(props: UploadButtonProps): JSX.Element {
  const { label, accept, path, fields = {}, onDone } = props;
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { busy, error, run } = useAction();
  const [percent, setPercent] = useState(0);
  const send = async (file: File): Promise<void> => {
    setPercent(0);
    await uploadForm(path, file, fields, setPercent);
    await queryClient.invalidateQueries({ queryKey: DOCUMENTS });
    onDone?.();
  };
  return (
    <div className="upload">
      <label className="file-picker button">
        {label}
        <input
          type="file"
          className="sr-only"
          accept={accept}
          disabled={busy}
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file !== undefined) {
              run(() => send(file));
            }
            event.target.value = "";
          }}
        />
      </label>
      {busy && <progress aria-label={t("files.progress")} max={100} value={percent} />}
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
