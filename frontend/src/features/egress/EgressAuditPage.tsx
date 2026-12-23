/** Egress audit (Phase 10 D8): metadata of every external send with its chain mark. The marks
 * come from the backend, which holds the key of the attestations (C7.1). */

import type { JSX } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import * as api from "../../lib/api/endpoints.js";
import type { EgressItem } from "../../lib/api/schema.js";

/** A purged conversation cannot be recomputed; that is no sign of tampering. */
export function markOf(item: EgressItem, brokenId: number | null): "verified" | "purged" | "broken" {
  if (item.verified) {
    return "verified";
  }
  const beforeBreak = brokenId === null || item.id < brokenId;
  return item.conversation_id === null && beforeBreak ? "purged" : "broken";
}

const MARK_CLASS = { verified: "green", purged: "yellow", broken: "red" } as const;

export function EgressAuditPage(): JSX.Element {
  const { t } = useTranslation();
  const audit = useQuery({ queryKey: ["egress-audit"], queryFn: api.egressAudit });
  const data = audit.data;
  return (
    <main className="egress-page">
      <h1>{t("egress.title")}</h1>
      {audit.isPending && <p>{t("common.loading")}</p>}
      {audit.isError && (
        <p className="error" role="alert">
          {t("egress.failed")}
        </p>
      )}
      {data !== undefined && (
        <>
          <p role="status" className={data.chain_ok ? "" : "error"} data-testid="chain-state">
            {data.chain_ok
              ? t("egress.chainOk", { count: data.checked })
              : t("egress.chainBroken", { id: data.broken_id })}
          </p>
          {data.items.length === 0 ? (
            <p className="hint">{t("egress.empty")}</p>
          ) : (
            <div className="table-scroll" role="region" aria-label={t("egress.title")} tabIndex={0}>
              <table>
                <thead>
                  <tr>
                    <th scope="col">{t("egress.time")}</th>
                    <th scope="col">{t("egress.provider")}</th>
                    <th scope="col">{t("chat.sensitivity")}</th>
                    <th scope="col">{t("egress.replaced")}</th>
                    <th scope="col">{t("egress.status")}</th>
                    <th scope="col">SHA-256</th>
                    <th scope="col">{t("egress.mark")}</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((item) => {
                    const mark = markOf(item, data.broken_id);
                    const counts = Object.entries(item.redaction_counts ?? {});
                    return (
                      <tr key={item.id}>
                        <td dir="ltr">{item.ts.slice(0, 19).replace("T", " ")}</td>
                        <td dir="ltr">
                          {item.provider} / {item.model_id}
                        </td>
                        <td>{item.sensitivity}</td>
                        <td dir="ltr">
                          {counts.map(([kind, n]) => `${kind} × ${String(n)}`).join(", ")}
                        </td>
                        <td>{item.status}</td>
                        <td dir="ltr">
                          <code>{item.payload_sha256?.slice(0, 12)}</code>
                        </td>
                        <td>
                          <span className={`badge ${MARK_CLASS[mark]}`}>{t(`egress.${mark}`)}</span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </main>
  );
}
