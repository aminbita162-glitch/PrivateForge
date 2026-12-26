/** Until the owner confirms the escrow, a lost disk is the loss of everything (Phase 16 D2). */

import type { JSX } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import * as api from "../../lib/api/endpoints.js";
import { navigate } from "../../lib/router.js";

export function EscrowView({ confirmed }: { confirmed: boolean }): JSX.Element | null {
  const { t } = useTranslation();
  if (confirmed) {
    return null;
  }
  return (
    <div className="alert-banner yellow" role="status" data-testid="escrow-warning">
      <span>{t("escrow.warning")}</span>
      <button
        type="button"
        className="icon"
        onClick={() => {
          navigate({ name: "settings" });
        }}
      >
        {t("escrow.open")}
      </button>
    </div>
  );
}

export function EscrowWarning(): JSX.Element | null {
  // A key of its own below "settings": the form must never start from this copy.
  const { data } = useQuery({ queryKey: ["settings", "escrow"], queryFn: api.settings });
  return data === undefined ? null : <EscrowView confirmed={data.escrow_confirmed ?? false} />;
}
