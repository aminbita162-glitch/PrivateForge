import { describe, expect, it } from "vitest";
import en from "../src/i18n/en.json";
import fa from "../src/i18n/fa.json";

// These strings use the English fallback.
const englishOnly = new Set([
  "chat.resumed",
  "common.workspaceChats",
  "dashboard.checking",
  "dashboard.confirmRestore",
  "dashboard.gateway",
  "dashboard.localOnly",
  "dashboard.mode",
  "dashboard.model",
  "dashboard.noModel",
  "dashboard.openChat",
  "dashboard.openFiles",
  "dashboard.reachable",
  "dashboard.recovery",
  "dashboard.recoveryEmpty",
  "dashboard.recoveryLoading",
  "dashboard.recoveryUnavailable",
  "dashboard.restore",
  "dashboard.status",
  "dashboard.title",
  "dashboard.unknown",
  "dashboard.unreachable",
  "files.attached",
  "files.gallery",
  "files.none",
  "projects.archive",
  "projects.archiveDownload",
  "projects.archiveEmpty",
  "projects.archiveFromChat",
  "projects.archiveItems",
  "projects.archiveResponse",
  "projects.archiveSave",
  "projects.archiveSaved",
  "projects.deleteArchive",
  "projects.new",
  "projects.sourcePrompt",
  "usage.credits",
  "usage.data",
  "usage.storedBytes",
  "voice.holdHint",
  "voice.recording",
]);

function flatten(value: Record<string, unknown>, prefix = ""): Set<string> {
  const keys = new Set<string>();
  for (const [key, child] of Object.entries(value)) {
    const path = prefix.length === 0 ? key : `${prefix}.${key}`;
    if (typeof child === "object" && child !== null) {
      for (const inner of flatten(child as Record<string, unknown>, path)) {
        keys.add(inner);
      }
    } else {
      keys.add(path);
    }
  }
  return keys;
}

describe("i18n catalogs", () => {
  it("catalogs contain the same keys apart from the English fallback strings", () => {
    const enKeys = flatten(en);
    const faKeys = flatten(fa);
    expect([...faKeys].filter((key) => !enKeys.has(key))).toEqual([]);
    expect([...enKeys].filter((key) => !faKeys.has(key)).sort()).toEqual([...englishOnly].sort());
  });

  it("no catalog value is empty", () => {
    for (const catalog of [en, fa]) {
      for (const key of flatten(catalog)) {
        const parts = key.split(".");
        let value: unknown = catalog;
        for (const part of parts) {
          value = (value as Record<string, unknown>)[part];
        }
        expect(typeof value).toBe("string");
        expect(String(value).trim().length).toBeGreaterThan(0);
      }
    }
  });
});