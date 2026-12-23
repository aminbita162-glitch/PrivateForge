/** fa/en catalogs with compile-time key parity (Phase 8 D5). */

import i18next from "i18next";
import { initReactI18next } from "react-i18next";
import en from "./en.json";
import fa from "./fa.json";
import { localStore, readPrefs } from "../lib/storage.js";

export type UiLanguage = "fa" | "en";

void i18next.use(initReactI18next).init({
  lng: readPrefs(localStore()).language,
  fallbackLng: "en",
  resources: {
    en: { translation: en },
    fa: { translation: fa },
  },
  interpolation: { escapeValue: false },
  returnNull: false,
});

/** Switch the UI language; mirrors <html lang/dir> for the RTL layout. */
export function setLanguage(language: UiLanguage): void {
  void i18next.changeLanguage(language);
  document.documentElement.lang = language;
  document.documentElement.dir = language === "fa" ? "rtl" : "ltr";
}

export default i18next;