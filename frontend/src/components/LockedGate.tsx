/** Locked overlay (Phase 8 D3): shown when the backend answers 423; the owner
 * must run `pfctl unlock` on the server. */

import type { JSX } from "react";
import { useTranslation } from "react-i18next";
import { useAuth } from "../app/stores.js";

export function LockedGate(): JSX.Element | null {
  const { t } = useTranslation();
  const locked = useAuth((state) => state.locked);
  const setLocked = useAuth((state) => state.setLocked);
  if (!locked) {
    return null;
  }
  const retry = (): void => {
    setLocked(false);
    window.location.reload();
  };
  return (
    <div className="overlay" role="alert">
      <div className="card">
        <h1>{t("locked.title")}</h1>
        <p>{t("locked.message")}</p>
        <button type="button" onClick={retry}>
          {t("locked.retry")}
        </button>
      </div>
    </div>
  );
}