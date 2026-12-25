/** Microphone button (Phase 14 D4): a click switches it on and off, holding it is push-to-talk. */

import { useRef, type JSX } from "react";
import { useTranslation } from "react-i18next";
import { usePrefs } from "../../app/stores.js";
import { useDictation } from "../../hooks/useDictation.js";
import { errorText } from "../../lib/errors.js";

/** A press that lasts longer ends the recording when it is let go. */
const HOLD_MS = 500;

export function DictationButton({ onText }: { onText: (text: string) => void }): JSX.Element {
  const { t } = useTranslation();
  const language = usePrefs((state) => state.prefs.dictationLanguage);
  const { state, error, start, finish } = useDictation(language, onText);
  /** Time of the press that started the recording. */
  const pressed = useRef<number | null>(null);

  const release = (): void => {
    const since = pressed.current;
    pressed.current = null;
    if (since !== null && performance.now() - since >= HOLD_MS) {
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
        title={t("voice.hint")}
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
          pressed.current = performance.now();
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
        {t(
          state === "recording"
            ? "voice.stopDictation"
            : state === "sending"
              ? "voice.transcribing"
              : "voice.dictate",
        )}
      </button>
      {error !== null && (
        <span className="error" role="alert">
          {errorText(t, error)}
        </span>
      )}
    </div>
  );
}
