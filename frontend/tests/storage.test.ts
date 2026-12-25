import { describe, expect, it } from "vitest";
import {
  DEFAULT_PREFS,
  parsePrefs,
  readPrefs,
  writePrefs,
  PREFS_KEY,
  type Prefs,
} from "../src/lib/storage.js";

function memoryStore(): { store: Map<string, string>; like: StorageLikeTest } {
  const map = new Map<string, string>();
  return {
    store: map,
    like: {
      getItem: (key: string) => map.get(key) ?? null,
      setItem: (key: string, value: string) => {
        map.set(key, value);
      },
    },
  };
}

interface StorageLikeTest {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

describe("parsePrefs", () => {
  it("falls back on null", () => {
    expect(parsePrefs(null)).toEqual(DEFAULT_PREFS);
  });

  it("falls back on malformed JSON", () => {
    expect(parsePrefs("not json")).toEqual(DEFAULT_PREFS);
  });

  it("falls back on a non-object value", () => {
    expect(parsePrefs("3")).toEqual(DEFAULT_PREFS);
  });

  it("falls back per field on unknown values", () => {
    const prefs = parsePrefs(
      JSON.stringify({
        language: "de",
        theme: "neon",
        defaultSensitivity: "SECRET",
        systemPrompt: 9,
        dictationLanguage: "de",
      }),
    );
    expect(prefs).toEqual(DEFAULT_PREFS);
  });

  it("accepts a valid persisted state", () => {
    const valid: Prefs = {
      language: "en",
      theme: "dark",
      defaultSensitivity: "LOCAL_ONLY",
      systemPrompt: "be terse",
      dictationLanguage: "fa",
    };
    expect(parsePrefs(JSON.stringify(valid))).toEqual(valid);
  });
});

describe("readPrefs/writePrefs", () => {
  it("round-trips under exactly one key", () => {
    const { store, like } = memoryStore();
    const prefs: Prefs = {
      language: "fa",
      theme: "dark",
      defaultSensitivity: "SENSITIVE",
      systemPrompt: "",
      dictationLanguage: "auto",
    };
    writePrefs(prefs, like);
    expect(store.size).toBe(1);
    expect(store.has(PREFS_KEY)).toBe(true);
    expect(readPrefs(like)).toEqual(prefs);
  });

  it("reads defaults from an empty store", () => {
    const { like } = memoryStore();
    expect(readPrefs(like)).toEqual(DEFAULT_PREFS);
    expect(readPrefs(null)).toEqual(DEFAULT_PREFS);
  });
});