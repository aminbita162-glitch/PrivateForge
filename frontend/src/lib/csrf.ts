/** CSRF token read from the `__Host-csrf` cookie (C4, Phase 8 D1).
 *
 * The token never touches localStorage/sessionStorage (R-064 lint rule and the
 * bundle test); the cookie is not HttpOnly by design so the client can echo it
 * back in `X-CSRF-Token` on every mutating request.
 */

export const CSRF_COOKIE = "__Host-csrf";
export const CSRF_HEADER = "X-CSRF-Token";

/** Parse a cookie header string and return the CSRF token, or null if absent. */
export function readCsrfToken(cookieSource: string): string | null {
  for (const part of cookieSource.split(";")) {
    const trimmed = part.trim();
    const eq = trimmed.indexOf("=");
    if (eq === -1) {
      continue;
    }
    const name = trimmed.slice(0, eq);
    if (name !== CSRF_COOKIE) {
      continue;
    }
    const value = trimmed.slice(eq + 1);
    if (value.length === 0) {
      return null;
    }
    return decodeURIComponent(value);
  }
  return null;
}