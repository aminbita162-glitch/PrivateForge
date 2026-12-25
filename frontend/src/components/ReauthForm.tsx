/** Password and authenticator code before a protected operation (C4). The values
 * live in the component state only and are gone when the form closes. */

import { useState, type FormEvent, type JSX } from "react";
import { useTranslation } from "react-i18next";
import { ApiError } from "../lib/api/client.js";
import * as api from "../lib/api/endpoints.js";
import type { ReauthScope } from "../lib/api/schema.js";
import { errorText } from "../lib/errors.js";

export interface ReauthFormProps {
  scope: ReauthScope;
  /** Runs once the server accepted the re-authentication. */
  action: () => Promise<void>;
  onCancel: () => void;
}

export function ReauthForm({ scope, action, onCancel }: ReauthFormProps): JSX.Element {
  const { t } = useTranslation();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const onSubmit = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.reauth(password, code.trim(), scope);
      await action();
    } catch (err) {
      const status = err instanceof ApiError ? err.status : 0;
      setError(
        status === 401
          ? t("reauth.rejected")
          : status === 429
            ? t("login.lockedHint")
            : errorText(t, err),
      );
      setBusy(false);
    }
  };

  return (
    <form className="reauth" aria-label={t("reauth.title")} onSubmit={(event) => void onSubmit(event)}>
      <p className="hint">{t("reauth.title")}</p>
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <label>
        {t("login.password")}
        <input
          type="password"
          name="reauth_password"
          autoComplete="current-password"
          value={password}
          onChange={(event) => {
            setPassword(event.target.value);
          }}
          required
        />
      </label>
      <label>
        {t("login.totpCode")}
        <input
          type="text"
          name="reauth_code"
          inputMode="numeric"
          autoComplete="one-time-code"
          value={code}
          onChange={(event) => {
            setCode(event.target.value);
          }}
          required
        />
      </label>
      <button type="submit" className="primary" disabled={busy}>
        {t("common.confirm")}
      </button>
      <button type="button" className="secondary" onClick={onCancel}>
        {t("common.cancel")}
      </button>
    </form>
  );
}
