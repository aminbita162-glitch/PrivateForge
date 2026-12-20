import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import process from "node:process";
import { afterEach, describe, expect, it } from "vitest";

const script = join(import.meta.dirname, "..", "..", "scripts", "check_dist_csp.mjs");
const dirs: string[] = [];

function fixture(files: Record<string, string>): string {
  const dir = mkdtempSync(join(tmpdir(), "pf-dist-"));
  dirs.push(dir);
  for (const [name, content] of Object.entries(files)) {
    const path = join(dir, name);
    mkdirSync(join(path, ".."), { recursive: true });
    writeFileSync(path, content);
  }
  return dir;
}

function passes(dir: string): boolean {
  try {
    execFileSync(process.execPath, [script, dir], { stdio: "pipe" });
    return true;
  } catch {
    return false;
  }
}

const clean =
  '<!doctype html><html><head><script type="module" crossorigin src="/assets/a.js"></script>' +
  '<link rel="stylesheet" href="/assets/a.css"></head><body><div id="root"></div></body></html>';

afterEach(() => {
  for (const dir of dirs.splice(0)) {
    rmSync(dir, { recursive: true, force: true });
  }
});

describe("check_dist_csp.mjs", () => {
  it("accepts a clean build", () => {
    expect(passes(fixture({ "index.html": clean, "assets/a.js": "x" }))).toBe(true);
  });

  it.each([
    ["inline script", clean.replace("<body>", "<body><script>alert(1)</script>")],
    ["script with src and content", clean.replace("></script>", ">x()</script>")],
    ["style element", clean.replace("</head>", "<style>p{}</style></head>")],
    ["style attribute", clean.replace('<div id="root">', '<div id="root" style="color:red">')],
    ["event handler", clean.replace('<div id="root">', '<div id="root" onclick="x()">')],
    ["javascript url", clean.replace('href="/assets/a.css"', 'href="javascript:x()"')],
  ])("rejects %s", (_name, html) => {
    expect(passes(fixture({ "index.html": html }))).toBe(false);
  });

  it("rejects source maps", () => {
    expect(passes(fixture({ "index.html": clean, "assets/a.js.map": "{}" }))).toBe(false);
  });

  it("rejects an empty output directory", () => {
    expect(passes(fixture({ "assets/a.js": "x" }))).toBe(false);
  });
});
