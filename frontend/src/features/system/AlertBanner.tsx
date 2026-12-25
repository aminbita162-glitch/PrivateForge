/** Active alerts on every page (Phase 15 D3); also when nobody has looked for a while. */

import { useEffect, type JSX } from "react";
import { useTranslation } from "react-i18next";
import type { AlertsReply } from "../../lib/api/schema.js";
import { navigate } from "../../lib/router.js";
import { SEVERITY_CLASS, useHealth } from "./health.js";

export function BannerView({ alerts }: { alerts: AlertsReply }): JSX.Element | null {
  const { t } = useTranslation();
  if (alerts.worst === null && !alerts.stale) {
    return null;
  }
  const texts = alerts.items.map(({ code }) => t(`system.alert.${code}`));
  if (alerts.stale) {
    texts.push(t("system.stale"));
  }
  return (
    <div
      className={`alert-banner ${SEVERITY_CLASS[alerts.worst ?? "warning"]}`}
      role="status"
      data-testid="alert-banner"
    >
      <span>{texts.join(" · ")}</span>
      <button
        type="button"
        className="icon"
        onClick={() => {
          navigate({ name: "system" });
        }}
      >
        {t("system.details")}
      </button>
    </div>
  );
}

/** `path`: a new page is a sign of the user, so an old answer is replaced. */
export function AlertBanner({ path }: { path: string }): JSX.Element | null {
  const { data, isStale, refetch } = useHealth();
  useEffect(() => {
    if (isStale) {
      void refetch();
    }
    // Only a new page asks again, not the end of the 60 seconds.
  }, [path]);
  return data === undefined ? null : <BannerView alerts={data.alerts} />;
}
