/** One action of a form: runs once at a time and keeps the text of its error. */

import { useState } from "react";
import { useTranslation } from "react-i18next";
import { errorText } from "../lib/errors.js";

export interface Action {
  busy: boolean;
  error: string | null;
  run: (work: () => Promise<unknown>) => void;
}

export function useAction(): Action {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = (work: () => Promise<unknown>): void => {
    if (busy) {
      return;
    }
    setBusy(true);
    setError(null);
    work()
      .catch((reason: unknown) => {
        setError(errorText(t, reason));
      })
      .finally(() => {
        setBusy(false);
      });
  };
  return { busy, error, run };
}
