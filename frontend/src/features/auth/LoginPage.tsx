/** Login flow (Phase 8 D3): credentials, optional TOTP step, recovery codes. */

import { useState, type FormEvent, type JSX } from "react";
import { useTranslation } from "react-i18next";
import * as api from "../../lib/api/endpoints.js";
import { ApiError } from "../../lib/api/client.js";
import type { MeReply } from "../../lib/api/schema.js";
import { useAuth } from "../../app/stores.js";
import { navigate } from "../../lib/router.js";

type Mode = "credentials" | "totp" | "recovery";

export function routeAfterLogin(me: MeReply): void {
  const auth = useAuth.getState();
  auth.setMe(me);
  if (me.must_change_password) {
    navigate({ name: "password" });
  } else if (!me.totp_enabled) {
    navigate({ name: "enroll" });
  } else {
    navigate({ name: "chat", conversationId: null });
  }
}

export function LoginPage(): JSX.Element {
  const { t } = useTranslation();
  const setLocked = useAuth((state) => state.setLocked);
  const [mode, setMode] = useState<Mode>("credentials");
  const [token, setToken] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [recoveryCode, setRecoveryCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const handleError = (err: unknown): void => {
    if (err instanceof ApiError) {
      if (err.status === 423) {
        setLocked(true);
        return;
      }
      if (err.status === 429) {
        setError(t("login.lockedHint"));
        return;
      }
      if (err.status === 401) {
        setError(t("login.invalidCredentials"));
        return;
      }
    }
    setError(t("common.error"));
  };

  const onCredentials = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const reply = await api.login({ email, password });
      if (reply.totp_required) {
        setToken(reply.token);
        setMode("totp");
      } else {
        const me = await api.loginTotp(reply.token, null);
        routeAfterLogin(me);
      }
    } catch (err) {
      handleError(err);
    } finally {
      setBusy(false);
    }
  };

  const onTotp = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    if (token === null) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const me = await api.loginTotp(token, code.trim().length === 0 ? null : code.trim());
      routeAfterLogin(me);
    } catch (err) {
      handleError(err);
    } finally {
      setBusy(false);
    }
  };

  const onRecovery = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.recoveryUse({ email, password, recovery_code: recoveryCode.trim() });
      setMode("credentials");
    } catch (err) {
      handleError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="login-page">
      <h1>{t("login.title")}</h1>
      {error !== null && <p className="error" role="alert">{error}</p>}
      {mode === "credentials" && (
        <form onSubmit={(event) => void onCredentials(event)}>
          <label>
            {t("login.email")}
            <input
              type="email"
              name="email"
              value={email}
              onChange={(event) => {
                setEmail(event.target.value);
              }}
              required
            />
          </label>
          <label>
            {t("login.password")}
            <input
              type="password"
              name="password"
              value={password}
              onChange={(event) => {
                setPassword(event.target.value);
              }}
              required
            />
          </label>
          <button type="submit" disabled={busy}>
            {t("login.submit")}
          </button>
          <button
            type="button"
            className="secondary"
            onClick={() => {
              setMode("recovery");
            }}
          >
            {t("login.switchToRecovery")}
          </button>
        </form>
      )}
      {mode === "totp" && (
        <form onSubmit={(event) => void onTotp(event)}>
          <h2>{t("login.totpTitle")}</h2>
          <label>
            {t("login.totpCode")}
            <input
              type="text"
              name="totp"
              inputMode="numeric"
              autoComplete="one-time-code"
              value={code}
              onChange={(event) => {
                setCode(event.target.value);
              }}
              required
            />
          </label>
          <button type="submit" disabled={busy}>
            {t("login.totpSubmit")}
          </button>
          <button
            type="button"
            className="secondary"
            onClick={() => {
              setMode("recovery");
            }}
          >
            {t("login.switchToRecovery")}
          </button>
        </form>
      )}
      {mode === "recovery" && (
        <form onSubmit={(event) => void onRecovery(event)}>
          <h2>{t("login.recoveryTitle")}</h2>
          <label>
            {t("login.email")}
            <input
              type="email"
              name="email"
              value={email}
              onChange={(event) => {
                setEmail(event.target.value);
              }}
              required
            />
          </label>
          <label>
            {t("login.password")}
            <input
              type="password"
              name="password"
              value={password}
              onChange={(event) => {
                setPassword(event.target.value);
              }}
              required
            />
          </label>
          <label>
            {t("login.recoveryCode")}
            <input
              type="text"
              name="recovery_code"
              value={recoveryCode}
              onChange={(event) => {
                setRecoveryCode(event.target.value);
              }}
              required
            />
          </label>
          <button type="submit" disabled={busy}>
            {t("login.recoverySubmit")}
          </button>
          <button
            type="button"
            className="secondary"
            onClick={() => {
              setMode("credentials");
            }}
          >
            {t("login.switchToTotp")}
          </button>
        </form>
      )}
    </main>
  );
}