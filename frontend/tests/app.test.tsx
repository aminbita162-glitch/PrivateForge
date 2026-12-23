import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { App } from "../src/app/App";
import { LoginPage } from "../src/features/auth/LoginPage";

describe("App shell", () => {
  it("renders a loading state before the session resolves", () => {
    const html = renderToStaticMarkup(<App />);
    expect(html).toContain("loading");
  });

  it("uses no inline style attributes or inline handlers", () => {
    const html = renderToStaticMarkup(<App />);
    expect(html).not.toMatch(/\sstyle\s*=/);
    expect(html).not.toMatch(/\son[a-z]+\s*=/i);
    expect(html).not.toMatch(/<script/i);
  });

  it("renders the login page as a landmark main region", () => {
    const html = renderToStaticMarkup(<LoginPage />);
    expect(html).toMatch(/<main[^>]*class="login-page"/);
    expect(html).toContain("<h1>");
  });
});