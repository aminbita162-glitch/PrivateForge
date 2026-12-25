/** The sessions of the user; another one ends only after a re-authentication (C4). */

import { useState, type JSX } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useAuth } from "../app/stores.js";
import * as api from "../lib/api/endpoints.js";
import { navigate } from "../lib/router.js";
import { ReauthForm } from "./ReauthForm.js";

/** Ending the own session, by its list entry or by a button, is a logout. */
export function useLogout(): () => void {
  const queryClient = useQueryClient();
  return () => {
    void api.logout().then(() => {
      queryClient.clear();
      useAuth.getState().setMe(null);
      navigate({ name: "login" });
    });
  };
}

export function SessionList(): JSX.Element {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const logout = useLogout();
  const sessions = useQuery({ queryKey: ["sessions"], queryFn: api.sessions });
  const [revoking, setRevoking] = useState<string | null>(null);

  const revoke = async (sessionId: string): Promise<void> => {
    await api.revokeSession(sessionId);
    setRevoking(null);
    await queryClient.invalidateQueries({ queryKey: ["sessions"] });
  };

  return (
    <section>
      <h2>{t("settings.sessions")}</h2>
      <ul className="sessions">
        {(sessions.data?.sessions ?? []).map((session) => (
          <li key={session.id}>
            <span>
              {session.current ? t("settings.sessionCurrent") : session.id}{" "}
              {t("settings.sessionSince", { date: session.created_at })}
            </span>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                if (session.current) {
                  logout();
                } else {
                  setRevoking(session.id);
                }
              }}
            >
              {session.current ? t("settings.revokeOwn") : t("settings.revoke")}
            </button>
          </li>
        ))}
      </ul>
      {revoking !== null && (
        <ReauthForm
          key={revoking}
          scope="revoke_other_session"
          action={() => revoke(revoking)}
          onCancel={() => {
            setRevoking(null);
          }}
        />
      )}
    </section>
  );
}
