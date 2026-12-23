/** Privacy report of the latest request (Phase 10 D8): kinds and numbers, never values. */

import type { JSX } from "react";
import { useTranslation } from "react-i18next";
import type { PrivacyReport } from "../../hooks/useMessageStream.js";

export function PrivacyBanner({ report }: { report: PrivacyReport }): JSX.Element {
  const { t } = useTranslation();
  const kinds = Object.entries(report.counts).map(([kind, count]) => `${kind} × ${String(count)}`);
  return (
    <div className="privacy-banner" role="status" data-testid="privacy-banner">
      {report.secretsMasked > 0 && <strong>{t("privacy.secretRemoved")}</strong>}
      <span>
        {t("privacy.replaced")} <bdi dir="ltr">{kinds.join(", ")}</bdi>
      </span>
    </div>
  );
}
