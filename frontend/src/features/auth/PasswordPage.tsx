/** Forced password change (Phase 8 D3): first login or after recovery. */

import { useState, type FormEvent, type JSX } from "react";
import { useTranslation } from "react-i18next";
import * as api from "../../lib/api/endpoints.js";
import { ApiError } from "../../lib/api/client.js";
import { useAuth } from "../../app/stores.js";
import { navigate } from "../../lib/router.js";
import { routeAfterLogin } from "./LoginPage.js";

export function PasswordPage(): JSX.Element {
  const { t } = useTranslation();
  const me = useAuth((state) => state.me);
  const setLocked = useAuth((state) => state.setLocked);
  const [currentPassword, setCurrent] = useState("");
  const [nextPassword, setNext] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const onSubmit = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.passwordChange({
        current_password: currentPassword,
        new_password: nextPassword,
      });
      if (me !== null) {
        routeAfterLogin({ ...me, must_change_password: false });
      } else {
        navigate({ name: "login" });
      }
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 423) {
          setLocked(true);
        } else {
          setError(`${t("password.policyHint")} (${err.code})`);
        }
      } else {
        setError(t("common.error"));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="login-page">
      <h1>{t("password.title")}</h1>
      {error !== null && <p className="error" role="alert">{error}</p>}
      <form onSubmit={(event) => void onSubmit(event)}>
        <label>
          {t("password.current")}
          <input
            type="password"
            name="current_password"
            value={currentPassword}
            onChange={(event) => {
              setCurrent(event.target.value);
            }}
            required
          />
        </label>
        <label>
          {t("password.next")}
          <input
            type="password"
            name="new_password"
            value={nextPassword}
            onChange={(event) => {
              setNext(event.target.value);
            }}
            required
          />
        </label>
        <p className="hint">{t("password.policyHint")}</p>
        <button type="submit" disabled={busy}>
          {t("password.submit")}
        </button>
      </form>
    </main>
  );
}