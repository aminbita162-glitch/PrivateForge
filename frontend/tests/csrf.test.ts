import { describe, expect, it } from "vitest";
import { readCsrfToken, CSRF_COOKIE } from "../src/lib/csrf.js";

describe("readCsrfToken", () => {
  it("reads the token from the cookie header", () => {
    const cookie = `other=1; ${CSRF_COOKIE}=abc%2Fdef; more=2`;
    expect(readCsrfToken(cookie)).toBe("abc/def");
  });

  it("returns null when absent", () => {
    expect(readCsrfToken("sid=x; theme=dark")).toBeNull();
  });

  it("returns null for an empty value", () => {
    expect(readCsrfToken(`${CSRF_COOKIE}=`)).toBeNull();
  });

  it("ignores a same-prefix cookie", () => {
    expect(readCsrfToken(`${CSRF_COOKIE}s=1; ${CSRF_COOKIE}=tok`)).toBe("tok");
  });

  it("reads a lone cookie", () => {
    expect(readCsrfToken(`${CSRF_COOKIE}=tok`)).toBe("tok");
  });
});