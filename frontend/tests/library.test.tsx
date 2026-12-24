import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CodeBlock, diffKind } from "../src/components/CodeBlock";
import { Markdown } from "../src/components/Markdown";
import { AnswerText } from "../src/features/chat/AnswerText";
import {
  endTemporary,
  endWithPage,
  startTemporary,
  useTemporary,
} from "../src/features/chat/temporary";
import { DocumentTable, Report, waiting } from "../src/features/library/DocumentTable";
import type { DocumentItem } from "../src/lib/api/schema";
import { splitSources } from "../src/lib/citations";
import { errorText } from "../src/lib/errors";
import { ApiError } from "../src/lib/api/client";
import { pathForRoute, routeFromPath } from "../src/lib/router";
import i18n from "../src/i18n/index";

const ANSWER = "Nordholm [1], not [7].\n\n---\n- [1] manual.pdf \u00b7 p. 2\n- [2] <b>x</b>.txt";

const DOCUMENT: DocumentItem = {
  id: "d",
  title: "plan.txt",
  mime: "text/plain",
  size: 1,
  state: "ready",
  chunks: 3,
  embedded: 2,
  project_id: null,
  created_at: "2026-01-01T00:00:00Z",
  report: null,
};

describe("citations", () => {
  it("takes only a list of sources at the very end", () => {
    expect(splitSources(ANSWER)).toEqual({
      text: "Nordholm [1], not [7].",
      sources: ["manual.pdf \u00b7 p. 2", "<b>x</b>.txt"],
    });
    for (const text of ["", "a\n\n---\n- item", "a\n\n---\n- [1] x\n\nmore"]) {
      expect(splitSources(text)).toEqual({ text, sources: [] });
    }
  });

  it("marks known sources and shows names as text", () => {
    const html = renderToStaticMarkup(<AnswerText content={ANSWER} />);
    expect(html.match(/<sup/g)).toHaveLength(1);
    expect(html).toContain('title="manual.pdf \u00b7 p. 2"');
    expect(html).toContain("&lt;b&gt;x&lt;/b&gt;.txt");
    expect(html).not.toContain("<b>");
  });

  it("leaves code alone", () => {
    const html = renderToStaticMarkup(<Markdown source={"`a[1]`"} sources={["x"]} />);
    expect(html).not.toContain("<sup");
  });
});

describe("code blocks", () => {
  it("shows a diff line by line", () => {
    const diff = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-old\n+new\n same";
    expect(diff.split("\n").map(diffKind)).toEqual([
      "file",
      "file",
      "hunk",
      "remove",
      "add",
      "same",
    ]);
    const html = renderToStaticMarkup(<Markdown source={`\`\`\`diff\n${diff}\n\`\`\``} />);
    expect(html).toContain('<span class="diff-add">+new');
    expect(html).toContain('<span class="diff-remove">-old');
  });

  it("offers copy and download, and nothing that changes a disk", () => {
    const html = renderToStaticMarkup(<CodeBlock code="x = 1" language="python" />);
    expect(html.match(/<button/g)).toHaveLength(2);
    expect(html).toContain("hljs");
  });

  it("shows code of an unknown or missing language as text", () => {
    for (const source of ["```klingon\nqapla\n```", "```\nplain\n```"]) {
      expect(renderToStaticMarkup(<Markdown source={source} />)).toMatch(/qapla|plain/);
    }
  });
});

describe("documents", () => {
  it("asks again only while something is read", () => {
    expect(waiting([])).toBe(false);
    expect(waiting([DOCUMENT])).toBe(false);
    expect(waiting([DOCUMENT, { ...DOCUMENT, state: "processing" }])).toBe(true);
  });

  it("names the files that an import left out", () => {
    const report = { files: 2, secret_files: [".env"], secrets: 3, links: 1, skipped: 4 };
    const html = renderToStaticMarkup(<Report report={report} />);
    expect(html).toContain(".env");
    expect(html).toContain("+2");
    const refused = renderToStaticMarkup(<Report report={{ refused: "REPO_UNSAFE_PATH" }} />);
    expect(refused).toContain('class="error"');
  });

  it("says when there are none", () => {
    expect(renderToStaticMarkup(<DocumentTable documents={[]} />)).toContain("hint");
  });
});

describe("temporary chat", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    useTemporary.setState({ id: null });
  });

  it("ends the old one before a new one, and with the page", async () => {
    const calls: [string, RequestInit][] = [];
    const page = new EventTarget();
    vi.stubGlobal("window", page);
    vi.stubGlobal("fetch", (path: string, init: RequestInit) => {
      calls.push([path, init]);
      const id = `chat-${String(calls.length)}`;
      const body = init.method === "DELETE" ? null : JSON.stringify({ id });
      return Promise.resolve(new Response(body, { status: body === null ? 204 : 201 }));
    });
    expect(await startTemporary("SENSITIVE")).toBe("chat-1");
    expect(calls[0]?.[1].body).toBe('{"temporary":true,"sensitivity":"SENSITIVE"}');
    expect(await startTemporary("SENSITIVE")).toBe("chat-3");
    expect(calls[1]?.[0]).toBe("/api/v1/conversations/chat-1");
    const stop = endWithPage();
    page.dispatchEvent(new Event("pagehide"));
    expect(calls[3]?.[0]).toBe("/api/v1/conversations/chat-3");
    expect(calls[3]?.[1]).toMatchObject({ method: "DELETE", keepalive: true });
    expect(useTemporary.getState().id).toBeNull();
    stop();
    await endTemporary();
    expect(calls).toHaveLength(4);
  });
});

describe("texts and routes", () => {
  it("explains known error codes and shows unknown ones", () => {
    const t = i18n.getFixedT("en");
    const text = (code: string): string => errorText(t, new ApiError(422, code, "", ""));
    expect(text("MEMORY_HAS_SECRET")).toContain("password or key");
    expect(text("SOMETHING_NEW")).toContain("SOMETHING_NEW");
    expect(errorText(t, new Error("x"))).toContain("UNKNOWN");
  });

  it.each(["projects", "documents", "memory"] as const)("has a page for %s", (name) => {
    expect(routeFromPath(`/${name}`)).toEqual({ name });
    expect(pathForRoute({ name })).toBe(`/${name}`);
  });
});
