import { describe, expect, it } from "vitest";
import en from "../src/i18n/en.json";
import fa from "../src/i18n/fa.json";

/** D5: the fa and en catalogs must carry exactly the same keys; a build with a
 * missing or extra key fails here (and tsc enforces the same statically). */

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
  it("fa and en have identical key sets", () => {
    const enKeys = flatten(en);
    const faKeys = flatten(fa);
    expect([...faKeys].sort()).toEqual([...enKeys].sort());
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