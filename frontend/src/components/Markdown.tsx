/** Markdown renderer (Phase 8 D4, ADD-29): react-markdown + remark-gfm +
 * rehype-sanitize with the hardened schema (src/lib/markdown/schema.ts):
 * no raw HTML, no external images, links confirmed and hardened, tables,
 * class-based highlight.js in code blocks (CodeBlock.tsx). No Mermaid. */

import { isValidElement, type JSX, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeSanitize from "rehype-sanitize";
import { rehypeCitations } from "../lib/citations.js";
import { schema } from "../lib/markdown/schema.js";
import { CodeBlock } from "./CodeBlock.js";
import { ConfirmLink } from "./ConfirmLink.js";

function blockOf(children: ReactNode): { code: string; language: string } | null {
  if (!isValidElement<{ className?: string; children?: ReactNode }>(children)) {
    return null;
  }
  const { className, children: code } = children.props;
  if (typeof code !== "string") {
    return null;
  }
  return { code, language: /language-([\w-]+)/.exec(className ?? "")?.[1] ?? "text" };
}

const components: Components = {
  a: ({ href, title, children }) => (
    <ConfirmLink href={href} title={title}>
      {children}
    </ConfirmLink>
  ),
  pre: ({ children }) => {
    const block = blockOf(children);
    return block === null ? <pre>{children}</pre> : <CodeBlock {...block} />;
  },
};

export interface MarkdownProps {
  source: string;
  /** Names of the sources that `[1]`, `[2]`, ... in the text stand for. */
  sources?: readonly string[];
}

const NO_SOURCES: readonly string[] = [];

export function Markdown({ source, sources = NO_SOURCES }: MarkdownProps): JSX.Element {
  return (
    <div className="markdown" dir="auto">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[
          [rehypeSanitize, schema],
          [rehypeCitations, { sources }],
        ]}
        components={components}
      >
        {source}
      </ReactMarkdown>
    </div>
  );
}
