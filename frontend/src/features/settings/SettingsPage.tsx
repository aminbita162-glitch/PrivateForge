/** Settings (Phase 8 D3): session list/revoke, default sensitivity, system
 * prompt, language, theme. */

import { useState, type JSX } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ReauthForm } from "../../components/ReauthForm.js";
import * as api from "../../lib/api/endpoints.js";
import { useAuth, usePrefs } from "../../app/stores.js";
import { navigate } from "../../lib/router.js";
import type { DictationLanguage, Sensitivity, Theme, UiLanguage } from "../../lib/storage.js";
import { setLanguage } from "../../i18n/index.js";

const SENSITIVITIES: Sensitivity[] = ["PUBLIC", "SENSITIVE", "LOCAL_ONLY"];

export function SettingsPage(): JSX.Element {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const {
    prefs,
    setTheme,
    setLanguage: setPrefLanguage,
    setDefaultSensitivity,
    setSystemPrompt,
    setDictationLanguage,
  } = usePrefs();
  const { theme } = prefs;
  const me = useAuth((state) => state.me);
  const sessions = useQuery({ queryKey: ["sessions"], queryFn: api.sessions });
  const [prompt, setPrompt] = useState(prefs.systemPrompt);

  const onLanguage = (language: UiLanguage): void => {
    setPrefLanguage(language);
    setLanguage(language);
  };

  const onTheme = (theme: Theme): void => {
    setTheme(theme);
    document.documentElement.dataset["theme"] = theme;
  };

  const [revoking, setRevoking] = useState<string | null>(null);

  const revoke = async (sessionId: string): Promise<void> => {
    await api.revokeSession(sessionId);
    setRevoking(null);
    await queryClient.invalidateQueries({ queryKey: ["sessions"] });
  };

  /** Ending the own session, by its list entry or by the button, is a logout. */
  const logout = (): void => {
    void api.logout().then(() => {
      queryClient.clear();
      useAuth.getState().setMe(null);
      navigate({ name: "login" });
    });
  };

  return (
    <main className="settings-page">
      <h1>{t("settings.title")}</h1>
      <section>
        <h2>{t("settings.language")}</h2>
        <label>
          <input
            type="radio"
            name="language"
            checked={prefs.language === "fa"}
            onChange={() => {
              onLanguage("fa");
            }}
          />
          {t("settings.languageFa")}
        </label>
        <label>
          <input
            type="radio"
            name="language"
            checked={prefs.language === "en"}
            onChange={() => {
              onLanguage("en");
            }}
          />
          {t("settings.languageEn")}
        </label>
      </section>
      <section>
        <h2>{t("settings.theme")}</h2>
        <label>
          <input
            type="radio"
            name="theme"
            checked={theme === "light"}
            onChange={() => {
              onTheme("light");
            }}
          />
          {t("settings.themeLight")}
        </label>
        <label>
          <input
            type="radio"
            name="theme"
            checked={theme === "dark"}
            onChange={() => {
              onTheme("dark");
            }}
          />
          {t("settings.themeDark")}
        </label>
      </section>
      <section>
        <h2 id="default-sensitivity-title">{t("settings.defaultSensitivity")}</h2>
        <div>
          <select
            aria-labelledby="default-sensitivity-title"
            data-testid="default-sensitivity"
            value={prefs.defaultSensitivity}
            onChange={(event) => {
              setDefaultSensitivity(event.target.value as Sensitivity);
            }}
          >
            {SENSITIVITIES.map((s) => (
              <option key={s} value={s}>
                {t(
                  s === "PUBLIC"
                    ? "chat.sensitivityPublic"
                    : s === "LOCAL_ONLY"
                      ? "chat.sensitivityLocalOnly"
                      : "chat.sensitivitySensitive",
                )}
              </option>
            ))}
          </select>
        </div>
      </section>
      <section>
        <h2 id="dictation-language-title">{t("settings.dictationLanguage")}</h2>
        <div>
          <select
            aria-labelledby="dictation-language-title"
            data-testid="dictation-language"
            value={prefs.dictationLanguage}
            onChange={(event) => {
              setDictationLanguage(event.target.value as DictationLanguage);
            }}
          >
            <option value="auto">{t("settings.dictationAuto")}</option>
            <option value="fa">{t("settings.languageFa")}</option>
          </select>
        </div>
      </section>
      <section>
        <h2 id="system-prompt-title">{t("settings.systemPrompt")}</h2>
        <p className="hint">{t("settings.systemPromptHint")}</p>
        <textarea
          aria-labelledby="system-prompt-title"
          value={prompt}
          onChange={(event) => {
            setPrompt(event.target.value);
          }}
          onBlur={() => {
            setSystemPrompt(prompt);
          }}
        />
      </section>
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
      <section>
        <button type="button" className="secondary" onClick={logout}>
          {t("settings.logout")}
        </button>
        {me !== null && <span className="hint">{me.email}</span>}
      </section>
      <p aria-live="polite" className="sr-only">
        {i18n.language}
      </p>
    </main>
  );
}