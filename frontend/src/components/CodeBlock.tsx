/** Code of an answer (Phase 13 D6): highlighted, or as a diff, with copy and download.
 * There is no way to apply a change to a disk, on purpose. */

import { Fragment, type JSX } from "react";
import { jsx, jsxs } from "react/jsx-runtime";
import { useTranslation } from "react-i18next";
import { toJsxRuntime } from "hast-util-to-jsx-runtime";
import { common, createLowlight } from "lowlight";
import type { Nodes } from "hast";
import { saveBlob } from "../lib/files.js";
import { CopyButton } from "./CopyButton.js";

const lowlight = createLowlight(common);

const SUFFIX: Record<string, string> = {
  bash: "sh",
  css: "css",
  diff: "diff",
  html: "html",
  java: "java",
  javascript: "js",
  js: "js",
  json: "json",
  jsx: "jsx",
  markdown: "md",
  patch: "diff",
  py: "py",
  python: "py",
  sh: "sh",
  sql: "sql",
  ts: "ts",
  tsx: "tsx",
  typescript: "ts",
  yaml: "yaml",
  yml: "yaml",
};

/** Highlight.js class-based rendering: hast -> React nodes, no innerHTML. */
export function highlightToNodes(code: string, language: string): React.ReactNode {
  if (!lowlight.registered(language)) {
    return code;
  }
  const tree = lowlight.highlight(language, code) as Nodes;
  return toJsxRuntime(tree, { Fragment, jsx, jsxs, development: false });
}

export type DiffKind = "file" | "hunk" | "add" | "remove" | "same";

export function diffKind(line: string): DiffKind {
  if (/^(?:diff |index |--- |\+\+\+ )/.test(line)) {
    return "file";
  }
  if (line.startsWith("@@")) {
    return "hunk";
  }
  if (line.startsWith("+")) {
    return "add";
  }
  return line.startsWith("-") ? "remove" : "same";
}

function Diff({ code }: { code: string }): JSX.Element {
  const lines = code.replace(/\n$/, "").split("\n");
  return (
    <code className="diff-view" data-testid="diff-view">
      {lines.map((line, index) => (
        // The position is the identity of a line; the list is never reordered.
        <span key={index} className={`diff-${diffKind(line)}`}>
          {`${line}\n`}
        </span>
      ))}
    </code>
  );
}

export interface CodeBlockProps {
  code: string;
  language: string;
}

export function CodeBlock({ code, language }: CodeBlockProps): JSX.Element {
  const { t } = useTranslation();
  const isDiff = language === "diff" || language === "patch";
  const name = isDiff ? "changes.diff" : `snippet.${SUFFIX[language] ?? "txt"}`;
  return (
    <figure className="code-block" dir="ltr">
      <figcaption>
        <span>{language}</span>
        <CopyButton text={code} className="icon code-copy" />
        <button
          type="button"
          className="icon"
          onClick={() => {
            saveBlob(new Blob([code]), name);
          }}
        >
          {t("files.download")}
        </button>
      </figcaption>
      <pre tabIndex={0}>
        {isDiff ? (
          <Diff code={code} />
        ) : (
          <code className={`language-${language} hljs`}>{highlightToNodes(code, language)}</code>
        )}
      </pre>
    </figure>
  );
}
