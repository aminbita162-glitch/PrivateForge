/** "Show what will be sent" (Phase 10 D8): the payload exactly as the gateway builds it. */

import type { JSX } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import * as api from "../../lib/api/endpoints.js";

export function PreviewDrawer(props: { messageId: string; onClose: () => void }): JSX.Element {
  const { t } = useTranslation();
  const preview = useQuery({
    queryKey: ["egress-preview", props.messageId],
    queryFn: () => api.egressPreview(props.messageId),
    // The conversation may have changed since the drawer was opened last.
    gcTime: 0,
  });
  const data = preview.data;
  return (
    <aside className="preview-drawer" aria-label={t("privacy.previewTitle")}>
      <header>
        <h2>{t("privacy.previewTitle")}</h2>
        <button type="button" className="secondary" onClick={props.onClose}>
          {t("common.close")}
        </button>
      </header>
      {preview.isPending && <p>{t("common.loading")}</p>}
      {preview.isError && (
        <p className="error" role="alert">
          {t("privacy.previewFailed")}
        </p>
      )}
      {data !== undefined && !data.external && <p>{t("privacy.staysLocal")}</p>}
      {data?.external === true && (
        <>
          <p className="hint">
            <bdi dir="ltr">
              {data.provider} / {data.model_id}
            </bdi>
          </p>
          {data.turns.map((turn, index) => (
            <section key={`${String(index)}-${turn.role}`}>
              <h3>{turn.role}</h3>
              <pre dir="auto">{turn.content}</pre>
            </section>
          ))}
          <p className="hint">
            SHA-256 <code dir="ltr">{data.payload_sha256}</code>
          </p>
        </>
      )}
    </aside>
  );
}
