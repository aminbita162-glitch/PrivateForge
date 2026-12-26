/** State of the system for the owner (Phase 15 D6): alerts, health, keys and sessions. */

import type { JSX } from "react";
import { useTranslation } from "react-i18next";
import { useAuth } from "../../app/stores.js";
import { SessionList } from "../../components/SessionList.js";
import type { AdminHealthReply, AlertsReply, KeysReply } from "../../lib/api/schema.js";
import { errorText } from "../../lib/errors.js";
import { SEVERITY_CLASS, useHealth } from "./health.js";
import { Operations } from "./Operations.js";

const CHECK_CLASS: Record<string, string> = { ok: "green", failed: "red" };

export function moment(value: string): string {
  return value.slice(0, 19).replace("T", " ");
}

function Alerts({ alerts }: { alerts: AlertsReply }): JSX.Element {
  const { t } = useTranslation();
  return (
    <section>
      <h2>{t("system.alerts")}</h2>
      {alerts.stale && <p className="error">{t("system.stale")}</p>}
      <p className="hint">
        {alerts.checked_at === null
          ? t("system.neverChecked")
          : t("system.checkedAt", { time: moment(alerts.checked_at) })}
      </p>
      {alerts.items.length === 0 && !alerts.stale && <p>{t("system.noAlerts")}</p>}
      <ul className="library">
        {alerts.items.map((alert) => (
          <li key={alert.code} className="library-row" data-testid="alert">
            <div>
              <span className={`badge ${SEVERITY_CLASS[alert.severity]}`}>
                {t(`system.${alert.severity}`)}
              </span>
              <strong>{t(`system.alert.${alert.code}`)}</strong>
              <code dir="ltr">{alert.code}</code>
            </div>
            <p className="hint" dir="ltr">
              {alert.detail}
              {alert.since !== null && ` (${moment(alert.since)} UTC)`}
            </p>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Health({ health }: { health: AdminHealthReply }): JSX.Element {
  const { t } = useTranslation();
  return (
    <section>
      <h2>{t("system.health")}</h2>
      <ul className="library">
        {Object.entries(health.checks).map(([name, result]) => (
          <li key={name} className="library-row">
            <div>
              <span className={`badge ${CHECK_CLASS[result] ?? "yellow"}`}>
                {t(`system.check.${result}`)}
              </span>
              <code dir="ltr">{name}</code>
            </div>
          </li>
        ))}
      </ul>
      <p data-testid="external-providers">
        {t(`system.external.${health.external_providers}`)}{" "}
        {health.reasons.length > 0 && <code dir="ltr">{health.reasons.join(", ")}</code>}
      </p>
    </section>
  );
}

function Keys({ keys }: { keys: KeysReply }): JSX.Element {
  const { t } = useTranslation();
  return (
    <section>
      <h2>{t("system.keys")}</h2>
      <p data-testid="unlock-state">
        <span className={`badge ${keys.state === "unlocked" ? "green" : "red"}`}>
          {t(`system.${keys.state}`)}
        </span>{" "}
        {t(`system.${keys.unlock_mode}`)}
      </p>
      <div className="table-scroll" role="region" aria-label={t("system.keys")} tabIndex={0}>
        <table>
          <thead>
            <tr>
              <th scope="col">{t("system.key")}</th>
              <th scope="col">{t("system.uses")}</th>
              <th scope="col">{t("system.limit")}</th>
              <th scope="col">{t("system.share")}</th>
            </tr>
          </thead>
          <tbody>
            {keys.counters.map((key) => (
              <tr key={`${key.kind}-${String(key.dek_id)}`} data-testid="key">
                <td dir="ltr">
                  {key.kind} #{key.dek_id} {key.active && t("system.active")}
                </td>
                <td dir="ltr">{key.uses}</td>
                <td dir="ltr">{key.limit}</td>
                <td dir="ltr">{((100 * key.uses) / key.limit).toFixed(2)}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export function SystemPage(): JSX.Element {
  const { t } = useTranslation();
  const health = useHealth();
  const owner = useAuth((state) => state.me?.role === "owner");
  return (
    <main className="library-page">
      <h1>{t("system.title")}</h1>
      {health.isPending && <p>{t("common.loading")}</p>}
      {health.isError && (
        <p className="error" role="alert">
          {errorText(t, health.error)}
        </p>
      )}
      {health.data !== undefined && (
        <>
          <Alerts alerts={health.data.alerts} />
          <Health health={health.data} />
          <Keys keys={health.data.keys} />
        </>
      )}
      {owner && <Operations />}
      <SessionList />
    </main>
  );
}
