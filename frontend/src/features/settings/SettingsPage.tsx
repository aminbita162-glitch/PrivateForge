/** Settings (Phase 8 D3, Phase 15 D6): what is kept on this device, the privacy settings of
 * the server and the sessions. */

import { useState, type JSX } from "react";
import { useTranslation } from "react-i18next";
import { SessionList, useLogout } from "../../components/SessionList.js";
import { useAuth, usePrefs } from "../../app/stores.js";
import { LANGUAGES, type DictationLanguage, type Theme, type UiLanguage } from "../../lib/storage.js";
import { setLanguage } from "../../i18n/index.js";
import { PolicySettings } from "./PolicySettings.js";

export function SettingsPage(): JSX.Element {
  const { t, i18n } = useTranslation();
  const {
    prefs,
    setTheme,
    setLanguage: setPrefLanguage,
    setSystemPrompt,
    setDictationLanguage,
  } = usePrefs();
  const { theme } = prefs;
  const me = useAuth((state) => state.me);
  const [prompt, setPrompt] = useState(prefs.systemPrompt);

  const onLanguage = (language: UiLanguage): void => {
    setPrefLanguage(language);
    setLanguage(language);
  };

  const onTheme = (theme: Theme): void => {
    setTheme(theme);
    document.documentElement.dataset["theme"] = theme;
  };

  const logout = useLogout();

  return (
    <main className="settings-page">
      <h1>{t("settings.title")}</h1>
      <section>
        <h2>{t("settings.language")}</h2>
        {LANGUAGES.map((language) => (
          <label key={language}>
            <input
              type="radio"
              name="language"
              value={language}
              checked={prefs.language === language}
              onChange={() => {
                onLanguage(language);
              }}
            />
            {language === "fa" || language === "en"
              ? t({ fa: "settings.languageFa", en: "settings.languageEn" }[language])
              : { de: "German", es: "Spanish" }[language]}
          </label>
        ))}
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
      <PolicySettings />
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
      <SessionList />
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