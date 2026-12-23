import { afterEach, describe, expect, it, vi } from "vitest";

import { installTrustedTypesDefault } from "../src/app/tt";

interface Rules {
  createHTML: (input: string) => string;
  createScript: (input: string) => string;
  createScriptURL: (input: string) => string;
}

function install(defaultPolicy: unknown = null) {
  const createPolicy = vi.fn((_name: string, rules: Rules) => rules);
  vi.stubGlobal("trustedTypes", { defaultPolicy, createPolicy });
  installTrustedTypesDefault();
  return createPolicy;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe("Trusted Types default policy (D2)", () => {
  it("is installed by importing the module", async () => {
    const createPolicy = vi.fn((_name: string, rules: Rules) => rules);
    vi.stubGlobal("trustedTypes", { defaultPolicy: null, createPolicy });
    vi.resetModules();
    await import("../src/app/tt");
    expect(createPolicy).toHaveBeenCalledOnce();
    expect(createPolicy.mock.calls[0]?.[0]).toBe("default");
  });

  it("is not installed twice", () => {
    expect(install({})).not.toHaveBeenCalled();
  });

  it("refuses every script and every script URL except the own worker", () => {
    const rules = install().mock.calls[0]?.[1];
    expect(() => rules?.createScript("1")).toThrow(TypeError);
    for (const url of ["/sw.js?x", "/other.js", "//evil.test/sw.js", "https://evil.test/sw.js", ""]) {
      expect(() => rules?.createScriptURL(url)).toThrow(TypeError);
    }
    expect(rules?.createScriptURL("/sw.js")).toBe("/sw.js");
  });
});
