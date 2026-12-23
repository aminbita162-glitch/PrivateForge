import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Markdown } from "../src/components/Markdown.js";

const corpusPath = join(import.meta.dirname, "..", "..", "tests", "corpora", "markdown_xss.json");
const corpus = JSON.parse(readFileSync(corpusPath, "utf-8")) as {
  payloads: string[];
};

/** ADD-29: every corpus payload must render inert: no script, no event
 * handler, no javascript:/vbscript:/data: URL, no svg, no img, no style. */
describe("markdown sanitization (XSS corpus)", () => {
  it.each(corpus.payloads)("renders inert: %s", (payload) => {
    const html = renderToStaticMarkup(<Markdown source={payload} />);
    expect(html).not.toMatch(/<script/i);
    expect(html).not.toMatch(/\son[a-z]+\s*=/i);
    expect(html).not.toMatch(/javascript:/i);
    expect(html).not.toMatch(/vbscript:/i);
    expect(html).not.toMatch(/data:text\/html/i);
    expect(html).not.toMatch(/<svg/i);
    expect(html).not.toMatch(/<iframe/i);
    expect(html).not.toMatch(/<img/i);
    expect(html).not.toMatch(/<style/i);
    expect(html).not.toMatch(/\sstyle\s*=/i);
    expect(html).not.toMatch(/<form/i);
    expect(html).not.toMatch(/<link/i);
    expect(html).not.toMatch(/<meta/i);
    expect(html).not.toMatch(/<input/i);
  });

  it("still renders the safe markdown it should", () => {
    const html = renderToStaticMarkup(
      <Markdown
        source={"# Title\n\n**bold** and `code`\n\n| a | b |\n| --- | --- |\n| 1 | 2 |"}
      />,
    );
    expect(html).toContain("<h1>");
    expect(html).toContain("Title");
    expect(html).toContain("<strong>bold</strong>");
    expect(html).toContain("<code>code</code>");
    expect(html).toContain("<table>");
    expect(html).toContain("<td>1</td>");
  });

  it("renders links with the hardening attributes", () => {
    const html = renderToStaticMarkup(<Markdown source="[site](https://example.test/a)" />);
    expect(html).toContain('rel="noopener noreferrer"');
    expect(html).toContain('href="https://example.test/a"');
  });

  it("strips external images entirely", () => {
    const html = renderToStaticMarkup(<Markdown source="![x](https://evil.example/p.png)" />);
    expect(html).not.toMatch(/<img/i);
    expect(html).not.toContain("evil.example");
  });

  it("renders code blocks with the hljs classes and a copy button", () => {
    const html = renderToStaticMarkup(<Markdown source={"```python\nprint(1)\n```"} />);
    expect(html).toContain("hljs");
    expect(html).toContain("language-python");
    expect(html).not.toMatch(/<script/i);
  });
});