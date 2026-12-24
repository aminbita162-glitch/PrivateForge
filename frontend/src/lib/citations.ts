/** Sources of an answer (Phase 13 D3): the backend stores them as a list at its end.
 * The text goes to the renderer without them; `[1]` in it points to the first one. */

import type { Element, ElementContent, Root } from "hast";

const FOOTER = /\n\n---\n((?:- \[\d+\] [^\n]*(?:\n|$))+)$/;
const MARK = /\[(\d{1,2})\]/g;

export interface Answer {
  text: string;
  sources: string[];
}

export function splitSources(content: string): Answer {
  const match = FOOTER.exec(content);
  if (match === null) {
    return { text: content, sources: [] };
  }
  const lines = (match[1] ?? "").trimEnd().split("\n");
  return {
    text: content.slice(0, match.index),
    sources: lines.map((line) => line.replace(/^- \[\d+\] /, "")),
  };
}

function marked(value: string, sources: readonly string[]): ElementContent[] {
  const found: ElementContent[] = [];
  let from = 0;
  for (const match of value.matchAll(MARK)) {
    const label = sources[Number(match[1]) - 1];
    if (label === undefined) {
      continue;
    }
    found.push({ type: "text", value: value.slice(from, match.index) });
    found.push({
      type: "element",
      tagName: "sup",
      properties: { className: ["citation"], title: label },
      children: [{ type: "text", value: match[0] }],
    });
    from = match.index + match[0].length;
  }
  found.push({ type: "text", value: value.slice(from) });
  return found;
}

/** Rehype step after the sanitizer: marks of known sources get their name as a hint. */
export function rehypeCitations(options: { sources: readonly string[] }): (tree: Root) => void {
  const visit = (node: Root | Element): void => {
    const children: ElementContent[] = [];
    for (const child of node.children) {
      if (child.type === "text") {
        children.push(...marked(child.value, options.sources));
      } else if (child.type !== "doctype") {
        if (child.type === "element" && child.tagName !== "code") {
          visit(child);
        }
        children.push(child);
      }
    }
    node.children = children;
  };
  return visit;
}
