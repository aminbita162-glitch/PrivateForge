/** Markdown renderer (Phase 8 D4, ADD-29): react-markdown + remark-gfm +
 * rehype-sanitize with the hardened schema (src/lib/markdown/schema.ts):
 * no raw HTML, no external images, links confirmed and hardened, tables,
 * class-based highlight.js in code blocks with a copy button. No Mermaid. */

import { Fragment, type JSX } from "react";
import { jsx, jsxs } from "react/jsx-runtime";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeSanitize from "rehype-sanitize";
import { toJsxRuntime } from "hast-util-to-jsx-runtime";
import { common, createLowlight } from "lowlight";
import type { Nodes } from "hast";
import { schema } from "../lib/markdown/schema.js";
import { ConfirmLink } from "./ConfirmLink.js";
import { CopyButton } from "./CopyButton.js";

const lowlight = createLowlight(common);

/** Highlight.js class-based rendering: hast -> React nodes, no innerHTML. */
export function highlightToNodes(code: string, language: string): React.ReactNode {
  const tree = lowlight.highlight(language, code) as Nodes;
  return toJsxRuntime(tree, { Fragment, jsx, jsxs, development: false });
}

const components: Components = {
  a: ({ href, title, children }) => (
    <ConfirmLink href={href} title={title}>
      {children}
    </ConfirmLink>
  ),
  code: ({ className, children }) => {
    const match = /language-([\w-]+)/.exec(className ?? "");
    const raw = typeof children === "string" ? children : "";
    if (match === null || raw.length === 0) {
      return <code className={className}>{children}</code>;
    }
    return (
      <code className={`language-${match[1] ?? ""} hljs`}>
        {highlightToNodes(raw, match[1] ?? "")}
        <CopyButton text={raw} className="code-copy" />
      </code>
    );
  },
};

export interface MarkdownProps {
  source: string;
}

export function Markdown({ source }: MarkdownProps): JSX.Element {
  return (
    <div className="markdown" dir="auto">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[[rehypeSanitize, schema]]}
        components={components}
      >
        {source}
      </ReactMarkdown>
    </div>
  );
}