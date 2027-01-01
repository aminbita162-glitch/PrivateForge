/** Gallery of the uploaded files and images (Phase 18 B), newest first. */

import { useEffect, useState, type JSX } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useAction } from "../../hooks/useAction.js";
import * as api from "../../lib/api/endpoints.js";
import type { FileItem } from "../../lib/api/schema.js";
import { fileContent, isImage, saveFile, stateOf } from "../../lib/files.js";

export const FILES = ["files"] as const;
const REFRESH_MS = 2500;

/** The worker is still busy with one of them, so the list has to be asked again. */
export function unfinished(files: readonly FileItem[]): boolean {
  return files.some((file) => ["scanning", "reading"].includes(stateOf(file)));
}

function Picture({ id, name }: { id: string; name: string }): JSX.Element | null {
  const [address, setAddress] = useState<string | null>(null);
  useEffect(() => {
    let created: string | null = null;
    let left = false;
    fileContent(id).then(
      (content) => {
        if (!left) {
          created = URL.createObjectURL(content);
          setAddress(created);
        }
      },
      () => undefined, // The name and the download stay.
    );
    return () => {
      left = true;
      if (created !== null) {
        URL.revokeObjectURL(created);
      }
    };
  }, [id]);
  return address === null ? null : <img src={address} alt={name} />;
}

function Item({ file }: { file: FileItem }): JSX.Element {
  const { t } = useTranslation();
  const { busy, error, run } = useAction();
  const state = stateOf(file);
  const name = file.original_name ?? file.id;
  const stored = file.scan_status === "CLEAN";
  return (
    <li className="gallery-item" data-testid="gallery-item" data-state={state}>
      {stored && isImage(file.mime) && <Picture id={file.id} name={name} />}
      <bdi className="name">{name}</bdi>
      <span className="badge">{t(`files.state.${state}`)}</span>
      {stored && (
        <button
          type="button"
          className="secondary"
          disabled={busy}
          onClick={() => {
            run(() => saveFile(file.id, name));
          }}
        >
          {t("files.download")}
        </button>
      )}
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </li>
  );
}

export function Gallery({ files }: { files: readonly FileItem[] }): JSX.Element {
  const { t } = useTranslation();
  if (files.length === 0) {
    return <p className="hint">{t("files.none")}</p>;
  }
  return (
    <ul className="gallery">
      {files.map((file) => (
        <Item key={file.id} file={file} />
      ))}
    </ul>
  );
}

export function FilesPage(): JSX.Element {
  const { t } = useTranslation();
  const files = useQuery({
    queryKey: FILES,
    queryFn: api.files,
    refetchInterval: (query) => {
      return unfinished(query.state.data?.files ?? []) ? REFRESH_MS : false;
    },
  });
  return (
    <main className="library-page">
      <h1>{t("files.gallery")}</h1>
      {files.isPending && <p>{t("common.loading")}</p>}
      {files.data !== undefined && <Gallery files={files.data.files} />}
    </main>
  );
}
