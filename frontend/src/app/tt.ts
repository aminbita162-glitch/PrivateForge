/** Trusted Types default policy (Phase 8 D2, C10): installed before any other
 * module renders. `createHTML` sanitizes through DOMPurify with a strict
 * allow-list (no style attributes); `createScript`/`createScriptURL` throw,
 * so no sink can introduce a script the CSP did not allow.
 *
 * The application itself never assigns innerHTML (R-064); this policy exists
 * so that any future or third-party sink stays inside the allow-list.
 */

import DOMPurify from "dompurify";
import type { Config } from "dompurify";

const ALLOWED_TAGS: string[] = [
  "a", "abbr", "b", "bdi", "blockquote", "br", "caption", "code", "dd", "del",
  "div", "dl", "dt", "em", "figcaption", "figure", "h1", "h2", "h3", "h4",
  "h5", "h6", "hr", "i", "img", "kbd", "li", "mark", "ol", "p", "pre", "q",
  "s", "samp", "small", "span", "strong", "sub", "summary", "sup", "table",
  "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul", "var",
];

const ALLOWED_ATTR: string[] = [
  "alt", "class", "colspan", "dir", "height", "href", "lang", "rowspan",
  "title", "width",
];

/** DOMPurify configuration of the default policy: html profile, no styles. */
export const PURIFY_CONFIG: Config = {
  RETURN_TRUSTED_TYPE: false,
  USE_PROFILES: { html: true },
  ALLOWED_TAGS: ALLOWED_TAGS,
  ALLOWED_ATTR: ALLOWED_ATTR,
  FORBID_ATTR: ["style"],
};

/** Sanitize exactly like the default Trusted Types policy does. */
export function sanitizeHtml(html: string): string {
  return DOMPurify.sanitize(html, PURIFY_CONFIG);
}

interface PolicyRules {
  createHTML: (input: string) => string;
  createScript: () => never;
  createScriptURL: () => never;
}

interface PolicyFactoryLike {
  defaultPolicy: unknown;
  createPolicy(name: "default", rules: PolicyRules): unknown;
}

export function installTrustedTypesDefault(): void {
  const scope = globalThis as { trustedTypes?: PolicyFactoryLike };
  const policyFactory = scope.trustedTypes;
  if (policyFactory === undefined || policyFactory.defaultPolicy !== null) {
    return;
  }
  policyFactory.createPolicy("default", {
    createHTML: (input: string): string => sanitizeHtml(input),
    createScript: (): never => {
      throw new TypeError("createScript is not allowed by the default policy");
    },
    createScriptURL: (): never => {
      throw new TypeError("createScriptURL is not allowed by the default policy");
    },
  });
}