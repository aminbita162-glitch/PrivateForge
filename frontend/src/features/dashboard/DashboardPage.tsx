/** Start page (Phase 18 B): mode, active model and state of the backend, and the ways on. */

import type { JSX } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useAction } from "../../hooks/useAction.js";
import * as api from "../../lib/api/endpoints.js";
import type { ModelsReply, RecoveryPointsReply, UserSettings } from "../../lib/api/schema.js";
import { navigate } from "../../lib/router.js";
import { FILES } from "../library/FilesPage.js";

const HEALTH_MS = 15_000;

export interface DashboardViewProps {
  /** Undefined while it is not known. */
  settings: Pick<UserSettings, "default_sensitivity"> | undefined;
  models: ModelsReply | undefined;
  /** Null while the first answer is missing. */
  reachable: boolean | null;
  hasFiles: boolean;
  recovery?: RecoveryPointsReply | null | undefined;
  onRestore?: (pointId: string) => void;
  restoreBusy?: boolean;
  restoreError?: string | null;
}

export function DashboardView(props: DashboardViewProps): JSX.Element {
  const { t } = useTranslation();
  const { settings, models, reachable, hasFiles } = props;
  const local = settings?.default_sensitivity === "LOCAL_ONLY";
  const model = models?.models.find((item) => item.id === models.active_id);
  const unknown = t("dashboard.unknown");
  const modelName = models === undefined ? unknown : (model?.display_name ?? t("dashboard.noModel"));
  return (
    <main className="library-page">
      <h1>{t("dashboard.title")}</h1>
      <div className="dashboard-cards">
        <section className="dashboard-card" data-testid="dashboard-mode">
          <h2>{t("dashboard.mode")}</h2>
          <p className="value">
            {settings === undefined
              ? unknown
              : t(local ? "dashboard.localOnly" : "dashboard.gateway")}
          </p>
        </section>
        <section className="dashboard-card" data-testid="dashboard-model">
          <h2>{t("dashboard.model")}</h2>
          <p className="value">
            <bdi>{modelName}</bdi>
          </p>
        </section>
        <section className="dashboard-card" data-testid="dashboard-status">
          <h2>{t("dashboard.status")}</h2>
          <p className="value" role="status">
            {reachable === null ? (
              t("dashboard.checking")
            ) : (
              <span className={`badge ${reachable ? "green" : "red"}`}>
                {t(reachable ? "dashboard.reachable" : "dashboard.unreachable")}
              </span>
            )}
          </p>
        </section>
      </div>
      <section className="dashboard-card">
        <h2>{t("dashboard.recovery")}</h2>
        {props.recovery === undefined || props.recovery === null ? (
          <p>
            {t(props.recovery === null ? "dashboard.recoveryUnavailable" : "dashboard.recoveryLoading")}
          </p>
        ) : props.recovery.points.length === 0 ? (
          <p>{t("dashboard.recoveryEmpty")}</p>
        ) : (
          <ul>
            {props.recovery.points.map((point) => (
              <li key={point.id}>
                <time dateTime={point.completed_at}>
                  {new Date(point.completed_at).toLocaleString("en")}
                </time>{" "}
                <code>{point.id}</code>{" "}
                {props.onRestore && (
                  <button
                    type="button"
                    disabled={props.restoreBusy}
                    onClick={() => {
                      if (window.confirm(t("dashboard.confirmRestore"))) {
                        props.onRestore?.(point.id);
                      }
                    }}
                  >
                    {t("dashboard.restore")}
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
        {props.restoreError && (
          <p className="error" role="alert">
            {props.restoreError}
          </p>
        )}
      </section>
      <div className="actions">
        <button
          type="button"
          className="primary"
          onClick={() => {
            navigate({ name: "chat", conversationId: null });
          }}
        >
          {t("dashboard.openChat")}
        </button>
        {hasFiles && (
          <button
            type="button"
            onClick={() => {
              navigate({ name: "files" });
            }}
          >
            {t("dashboard.openFiles")}
          </button>
        )}
      </div>
    </main>
  );
}

export function DashboardPage(): JSX.Element {
  const queryClient = useQueryClient();
  const restore = useAction();
  // A key of its own below "settings": the form must never start from this copy.
  const settings = useQuery({ queryKey: ["settings", "dashboard"], queryFn: api.settings });
  const models = useQuery({ queryKey: ["models"], queryFn: api.models });
  const files = useQuery({ queryKey: FILES, queryFn: api.files });
  const recovery = useQuery({ queryKey: ["recovery"], queryFn: api.recoveryPoints });
  const health = useQuery({
    queryKey: ["health"],
    queryFn: api.health,
    refetchInterval: HEALTH_MS,
    refetchOnWindowFocus: true,
    // The server may be this computer, so it is asked without an internet connection as well.
    networkMode: "always",
  });
  return (
    <DashboardView
      settings={settings.data}
      models={models.data}
      reachable={health.isPending ? null : !health.isError}
      hasFiles={(files.data?.files.length ?? 0) > 0}
      recovery={recovery.data ?? (recovery.isError ? null : undefined)}
      onRestore={(pointId) => {
        restore.run(async () => {
          const point = await api.restoreRecoveryPoint(pointId);
          await Promise.all([
            queryClient.invalidateQueries({ queryKey: ["tree", point.conversation_id] }),
            queryClient.invalidateQueries({ queryKey: ["conversations"] }),
          ]);
          navigate({ name: "chat", conversationId: point.conversation_id });
        });
      }}
      restoreBusy={restore.busy}
      restoreError={restore.error}
    />
  );
}
