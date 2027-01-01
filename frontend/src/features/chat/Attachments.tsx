/** Attachments of the next question (Phase 12 D8): chips, and what happens with pictures. */

import type { JSX } from "react";
import { useTranslation } from "react-i18next";
import type { Attached } from "../../hooks/useAttachments.js";
import { saveFile } from "../../lib/files.js";

export type ImageMode = "ocr_text" | "local_vlm" | "sanitized";

/** The ways that are open for these files; an unreadable picture may only stay local. */
export function allowedModes(items: readonly Attached[]): ImageMode[] {
  const unreliable = items.some((item) => item.image && item.state === "unreliable");
  return unreliable ? ["local_vlm"] : ["ocr_text", "local_vlm", "sanitized"];
}

/** Whether the question can be sent: every file is finished and none is blocked. */
export function sendable(items: readonly Attached[]): boolean {
  return items.every((item) => {
    return item.id !== null && (item.state === "ready" || (item.image && item.state === "unreliable"));
  });
}

export interface AttachmentsProps {
  items: Attached[];
  mode: ImageMode;
  onMode: (mode: ImageMode) => void;
  onRemove: (key: string) => void;
}

export function Attachments({ items, mode, onMode, onRemove }: AttachmentsProps): JSX.Element {
  const { t } = useTranslation();
  const modes = allowedModes(items);
  return (
    <div className="attachments">
      <p>{t("files.attached", { number: items.length })}</p>
      <ul aria-label={t("files.title")} aria-live="polite">
        {items.map((item) => (
          <li key={item.key} className="file-chip" data-state={item.state}>
            <bdi>{item.name}</bdi>
            <span className="badge">{t(`files.state.${item.state}`)}</span>
            {item.state === "uploading" && (
              <progress max={100} value={item.percent} aria-label={t("files.progress")} />
            )}
            {item.errorCode !== null && <code dir="ltr">{item.errorCode}</code>}
            {item.id !== null && (item.state === "ready" || item.state === "unreliable") && (
              <button
                type="button"
                className="icon"
                onClick={() => {
                  void saveFile(item.id ?? "", item.name).catch(() => undefined);
                }}
              >
                {t("files.download")}
              </button>
            )}
            <button
              type="button"
              className="icon"
              aria-label={t("files.remove", { name: item.name })}
              onClick={() => {
                onRemove(item.key);
              }}
            >
              ×
            </button>
          </li>
        ))}
      </ul>
      {items.some((item) => item.image) && (
        <label className="image-mode">
          {t("files.imageMode")}
          <select
            data-testid="image-mode"
            value={modes.includes(mode) ? mode : modes[0]}
            onChange={(event) => {
              const next = modes.find((value) => value === event.target.value);
              if (next !== undefined) {
                onMode(next);
              }
            }}
          >
            {modes.map((value) => (
              <option key={value} value={value}>
                {t(`files.mode.${value}`)}
              </option>
            ))}
          </select>
        </label>
      )}
      {items.some((item) => item.state === "unreliable") && (
        <p className="hint">{t("files.unreliableHint")}</p>
      )}
      <p className="hint">{t("files.cleanHint")}</p>
    </div>
  );
}
