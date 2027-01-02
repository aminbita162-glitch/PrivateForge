/** Microphone button (Phase 14 D4, Phase 18 E): it records while it is pressed. Keyboard and
 * assistive technology cannot hold it, so their click switches it on and off. */

import { useRef, type JSX } from "react";
import { useTranslation } from "react-i18next";
import { usePrefs } from "../../app/stores.js";
import { useDictation } from "../../hooks/useDictation.js";
import { errorText } from "../../lib/errors.js";

function MicrophoneIcon(): JSX.Element {
  return (
    <svg className="microphone" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d="M12 15a3.5 3.5 0 0 0 3.5-3.5v-6a3.5 3.5 0 0 0-7 0v6A3.5 3.5 0 0 0 12 15z" />
      <path d="M18 11.5a6 6 0 0 1-12 0H4a8 8 0 0 0 7 7.9V22h2v-2.6a8 8 0 0 0 7-7.9z" />
    </svg>
  );
}

export function DictationButton({ onText }: { onText: (text: string) => void }): JSX.Element {
  const { t } = useTranslation();
  const language = usePrefs((state) => state.prefs.dictationLanguage);
  const { state, error, start, finish } = useDictation(language, onText);
  /** The pointer that started the recording is still down. */
  const pressed = useRef(false);

  const release = (): void => {
    if (pressed.current) {
      pressed.current = false;
      finish();
    }
  };

  return (
    <div className="dictation">
      <button
        type="button"
        className={state === "recording" ? "secondary recording" : "secondary"}
        aria-pressed={state === "recording"}
        disabled={state === "sending"}
        title={t("voice.holdHint")}
        data-testid="dictation"
        data-state={state}
        onPointerDown={(event) => {
          if (event.button !== 0) {
            return;
          }
          if (state === "recording") {
            finish();
            return;
          }
          event.currentTarget.setPointerCapture(event.pointerId);
          pressed.current = true;
          start();
        }}
        onPointerUp={release}
        onPointerCancel={release}
        onClick={(event) => {
          // Keyboard and assistive technology send a click without a pointer.
          if (event.detail === 0) {
            (state === "recording" ? finish : start)();
          }
        }}
      >
        <MicrophoneIcon />
        {t(
          state === "recording"
            ? "voice.stopDictation"
            : state === "sending"
              ? "voice.transcribing"
              : "voice.dictate",
        )}
      </button>
      <div role="status">
        {state === "recording" && <span className="badge red">{t("voice.recording")}</span>}
      </div>
      {error !== null && (
        <span className="error" role="alert">
          {errorText(t, error)}
        </span>
      )}
    </div>
  );
}
