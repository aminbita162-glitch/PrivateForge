import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { App } from "../src/app/App";

describe("App placeholder", () => {
  it("renders the product name", () => {
    const html = renderToStaticMarkup(<App />);
    expect(html).toContain("PrivateForge");
  });

  it("sets dir=auto for bidirectional text", () => {
    const html = renderToStaticMarkup(<App />);
    expect(html).toMatch(/<main[^>]*dir="auto"/);
  });

  it("uses no inline style attributes", () => {
    const html = renderToStaticMarkup(<App />);
    expect(html).not.toMatch(/\sstyle=/);
  });
});
