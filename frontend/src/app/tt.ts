/** Trusted Types default policy (Phase 8 D2, C10): installed before any other
 * module renders. `createHTML` sanitizes through DOMPurify with a strict
 * allow-list (no style attributes); `createScript`/`createScriptURL` throw,
 * so no sink can introduce a script the CSP did not allow. The one exception is
 * the constant URL of the own service worker (KG-032): registering a worker is a
 * script URL sink, and the CSP admits no second policy.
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

/** DOMPurify configuration of the default policy. The allow-list is a subset of the
 * html profile and replaces it: USE_PROFILES would override both lists (KG-032). */
export const PURIFY_CONFIG: Config = {
  RETURN_TRUSTED_TYPE: false,
  ALLOWED_TAGS: ALLOWED_TAGS,
  ALLOWED_ATTR: ALLOWED_ATTR,
  FORBID_ATTR: ["style"],
};

/** Sanitize exactly like the default Trusted Types policy does. */
export function sanitizeHtml(html: string): string {
  return DOMPurify.sanitize(html, PURIFY_CONFIG);
}

/** The only script URL the default policy lets through (D6). */
export const SERVICE_WORKER_URL = "/sw.js";

interface PolicyRules {
  createHTML: (input: string) => string;
  createScript: () => never;
  createScriptURL: (input: string) => string;
}

type Policy = NonNullable<Config["TRUSTED_TYPES_POLICY"]>;

interface PolicyFactoryLike {
  defaultPolicy: unknown;
  createPolicy(name: "default", rules: PolicyRules): Policy;
}

export function installTrustedTypesDefault(): void {
  const scope = globalThis as { trustedTypes?: PolicyFactoryLike };
  const policyFactory = scope.trustedTypes;
  if (policyFactory === undefined || policyFactory.defaultPolicy !== null) {
    return;
  }
  // DOMPurify parses into an inert document, which is an HTML sink as well. It gets
  // this policy (the CSP forbids one of its own), and the nested call passes through.
  let sanitizing = false;
  const policy: Policy = policyFactory.createPolicy("default", {
    createHTML: (input: string): string => {
      if (sanitizing) {
        return input;
      }
      sanitizing = true;
      try {
        return DOMPurify.sanitize(input, {
          ...PURIFY_CONFIG,
          RETURN_TRUSTED_TYPE: false,
          TRUSTED_TYPES_POLICY: policy,
        });
      } finally {
        sanitizing = false;
      }
    },
    createScript: (): never => {
      throw new TypeError("createScript is not allowed by the default policy");
    },
    createScriptURL: (input: string): string => {
      if (input === SERVICE_WORKER_URL) {
        return input;
      }
      throw new TypeError("createScriptURL is not allowed by the default policy");
    },
  });
}

// Importing this module first is what installs the policy (main.tsx).
installTrustedTypesDefault();
