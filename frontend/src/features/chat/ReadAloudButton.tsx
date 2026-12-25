import type { JSX } from "react";
import { useTranslation } from "react-i18next";
import { errorText } from "../../lib/errors.js";
import { useReadAloud, type Readable } from "./readAloud.js";

export function ReadAloudButton({ message }: { message: Readable }): JSX.Element {
  const { t } = useTranslation();
  const { messageId, phase, failed, start, stop } = useReadAloud();
  const active = messageId === message.id;
  return (
    <>
      <button
        type="button"
        className="icon"
        aria-pressed={active}
        data-testid="read-aloud"
        data-state={active ? phase : "idle"}
        onClick={() => {
          if (active) {
            stop();
          } else {
            start({ id: message.id, content: message.content });
          }
        }}
      >
        {t(active ? "voice.stopReading" : "voice.read")}
      </button>
      {failed?.messageId === message.id && (
        <span className="error" role="alert">
          {errorText(t, failed.reason)}
        </span>
      )}
    </>
  );
}
