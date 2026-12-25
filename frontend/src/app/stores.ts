/** Client state (Phase 8 D1): zustand stores for auth/session and the
 * persisted UI preferences. Server state lives in TanStack Query. */

import { create } from "zustand";
import type { MeReply } from "../lib/api/schema.js";
import {
  localStore,
  readPrefs,
  writePrefs,
  type DictationLanguage,
  type Prefs,
  type Sensitivity,
  type Theme,
  type UiLanguage,
} from "../lib/storage.js";

interface AuthState {
  me: MeReply | null;
  locked: boolean;
  setMe: (me: MeReply | null) => void;
  setLocked: (locked: boolean) => void;
}

export const useAuth = create<AuthState>()((set) => ({
  me: null,
  locked: false,
  setMe: (me) => {
    set({ me });
  },
  setLocked: (locked) => {
    set({ locked });
  },
}));

interface PrefsState {
  prefs: Prefs;
  setLanguage: (language: UiLanguage) => void;
  setTheme: (theme: Theme) => void;
  setDefaultSensitivity: (sensitivity: Sensitivity) => void;
  setSystemPrompt: (prompt: string) => void;
  setDictationLanguage: (language: DictationLanguage) => void;
}

function persistPrefs(prefs: Prefs): void {
  const store = localStore();
  if (store !== null) {
    writePrefs(prefs, store);
  }
}

export const usePrefs = create<PrefsState>()((set, get) => ({
  prefs: readPrefs(localStore()),
  setLanguage: (language) => {
    const prefs = { ...get().prefs, language };
    persistPrefs(prefs);
    set({ prefs });
  },
  setTheme: (theme) => {
    const prefs = { ...get().prefs, theme };
    persistPrefs(prefs);
    set({ prefs });
  },
  setDefaultSensitivity: (defaultSensitivity) => {
    const prefs = { ...get().prefs, defaultSensitivity };
    persistPrefs(prefs);
    set({ prefs });
  },
  setSystemPrompt: (systemPrompt) => {
    const prefs = { ...get().prefs, systemPrompt };
    persistPrefs(prefs);
    set({ prefs });
  },
  setDictationLanguage: (dictationLanguage) => {
    const prefs = { ...get().prefs, dictationLanguage };
    persistPrefs(prefs);
    set({ prefs });
  },
}));