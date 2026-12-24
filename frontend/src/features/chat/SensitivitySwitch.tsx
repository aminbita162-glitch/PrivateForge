/** Sensitivity of a conversation (Phase 10 D8): it can be raised, never lowered. */

import type { JSX } from "react";
import { useTranslation } from "react-i18next";

export const LEVELS = ["PUBLIC", "SENSITIVE", "LOCAL_ONLY"] as const;
export type Level = (typeof LEVELS)[number];

export const LEVEL_LABELS: Record<Level, string> = {
  PUBLIC: "chat.sensitivityPublic",
  SENSITIVE: "chat.sensitivitySensitive",
  LOCAL_ONLY: "chat.sensitivityLocalOnly",
};

/** The current level and everything above it; an unknown one offers only the strictest. */
export function allowedLevels(current: string): readonly Level[] {
  const index = LEVELS.findIndex((level) => level === current);
  return index < 0 ? ["LOCAL_ONLY"] : LEVELS.slice(index);
}

export function SensitivitySwitch(props: {
  value: string;
  className: string;
  disabled: boolean;
  onRaise: (level: Level) => void;
}): JSX.Element {
  const { t } = useTranslation();
  const levels = allowedLevels(props.value);
  return (
    <select
      className={props.className}
      data-testid="sensitivity-switch"
      aria-label={t("chat.sensitivity")}
      title={t("privacy.raiseOnly")}
      value={props.value}
      disabled={props.disabled || levels.length < 2}
      onChange={(event) => {
        const next = levels.find((level) => level === event.target.value);
        if (next !== undefined && next !== props.value) {
          props.onRaise(next);
        }
      }}
    >
      {levels.map((level) => (
        <option key={level} value={level}>
          {t(LEVEL_LABELS[level])}
        </option>
      ))}
    </select>
  );
}
