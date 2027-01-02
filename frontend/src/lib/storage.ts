/** Local preference storage (Phase 8 D1, D5).
 *
 * Only non-sensitive UI preferences are persisted, under the single key
 * `pf-prefs`. Tokens, session secrets and any credential material must never
 * reach localStorage/sessionStorage (R-064; enforced by the eslint rule in
 * eslint.config.js and the bundle test tests/bundle-storage.test.ts).
 */

export type Theme = "light" | "dark";
export const LANGUAGES = ["fa", "en", "de", "es"] as const;
export type UiLanguage = (typeof LANGUAGES)[number];
export type DictationLanguage = "auto" | "fa";

export interface Prefs {
  language: UiLanguage;
  theme: Theme;
  systemPrompt: string;
  dictationLanguage: DictationLanguage;
}

export const PREFS_KEY = "pf-prefs";

export const DEFAULT_PREFS: Prefs = {
  language: "fa",
  theme: "light",
  systemPrompt: "",
  dictationLanguage: "auto",
};

const DICTATION_LANGUAGES: readonly string[] = ["auto", "fa"];
const THEMES: readonly string[] = ["light", "dark"];

function pick(value: unknown, allowed: readonly string[]): string | null {
  return typeof value === "string" && allowed.includes(value) ? value : null;
}

/** Parse persisted preferences; anything unknown or malformed falls back. */
export function parsePrefs(raw: string | null): Prefs {
  const fallback: Prefs = { ...DEFAULT_PREFS };
  if (raw === null) {
    return fallback;
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw) as unknown;
  } catch {
    return fallback;
  }
  if (typeof parsed !== "object" || parsed === null) {
    return fallback;
  }
  const record = parsed as Record<string, unknown>;
  const language = pick(record["language"], LANGUAGES) ?? DEFAULT_PREFS.language;
  const theme = pick(record["theme"], THEMES) ?? DEFAULT_PREFS.theme;
  const systemPrompt =
    typeof record["systemPrompt"] === "string" ? record["systemPrompt"] : DEFAULT_PREFS.systemPrompt;
  const dictationLanguage =
    pick(record["dictationLanguage"], DICTATION_LANGUAGES) ?? DEFAULT_PREFS.dictationLanguage;
  return {
    language: language as UiLanguage,
    theme: theme as Theme,
    systemPrompt,
    dictationLanguage: dictationLanguage as DictationLanguage,
  };
}

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

/** The browser preference storage; null outside a browser (tests, SSR). */
export function localStore(): StorageLike | null {
  return typeof window === "undefined" ? null : window.localStorage;
}

export function readPrefs(store: StorageLike | null): Prefs {
  return parsePrefs(store === null ? null : store.getItem(PREFS_KEY));
}

export function writePrefs(prefs: Prefs, store: StorageLike): void {
  store.setItem(PREFS_KEY, JSON.stringify(prefs));
}