/** Hardened rehype-sanitize schema for message markdown (Phase 8 D4, ADD-29).
 *
 * No raw HTML passes anyway (react-markdown parses; no rehype-raw), but the
 * schema is the second line of defense:
 * - no `img` at all: external images are neutralized, not rendered;
 * - `a` keeps only href/title, restricted to http(s)/mailto/relative;
 * - no id/name (clobber), no style, no class outside `code`;
 * - no forms, iframes, svg, script or event handlers by construction.
 */

import type { Schema } from "hast-util-sanitize";

export const schema: Schema = {
  tagNames: [
    "a", "b", "blockquote", "br", "code", "dd", "del", "details", "div", "dl",
    "dt", "em", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "kbd", "li",
    "mark", "ol", "p", "pre", "q", "s", "samp", "span", "strong", "sub",
    "summary", "sup", "table", "tbody", "td", "tfoot", "th", "thead", "tr",
    "u", "ul", "var",
  ],
  attributes: {
    a: ["href", "title"],
    code: ["className"],
    del: ["cite"],
    th: ["colspan", "rowspan", "scope"],
    td: ["colspan", "rowspan"],
  },
  protocols: {
    href: ["http", "https", "mailto"],
  },
  clobber: [],
  clobberPrefix: "",
  ancestors: {},
  strip: ["meta"],
};