#!/usr/bin/env node
// Strict-CSP check of the frontend build output (C10): no inline <script>, no
// <style> elements, no style= or on*= attributes, no javascript: URLs and no
// source maps. Usage: node scripts/check_dist_csp.mjs <dist-dir>
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import process from "node:process";

const dir = process.argv[2];
if (!dir) {
  process.stderr.write("usage: check_dist_csp.mjs <dist-dir>\n");
  process.exit(2);
}

function walk(path) {
  return readdirSync(path).flatMap((name) => {
    const full = join(path, name);
    return statSync(full).isDirectory() ? walk(full) : [full];
  });
}

const rules = [
  { re: /<script\b(?![^>]*\bsrc\s*=)[^>]*>/gi, why: "inline <script> without src" },
  { re: /<script\b[^>]*>[^<]+<\/script>/gi, why: "<script> with inline content" },
  { re: /<style\b/gi, why: "<style> element" },
  { re: /<[^>]+\sstyle\s*=/gi, why: "style= attribute" },
  { re: /<[^>]+\son[a-z]+\s*=/gi, why: "on*= event handler attribute" },
  { re: /javascript:/gi, why: "javascript: URL" },
];

let files;
try {
  files = walk(dir);
} catch {
  process.stderr.write(`FAIL: cannot read ${dir}\n`);
  process.exit(1);
}
const failures = [];
const htmlFiles = files.filter((f) => f.endsWith(".html"));
if (htmlFiles.length === 0) {
  failures.push(`${dir}: no HTML file found`);
}
for (const file of files) {
  const rel = relative(dir, file);
  if (file.endsWith(".map")) {
    failures.push(`${rel}: source map present`);
  }
  if (!file.endsWith(".html")) {
    continue;
  }
  const text = readFileSync(file, "utf8");
  for (const { re, why } of rules) {
    if (text.match(re)) {
      failures.push(`${rel}: ${why}`);
    }
  }
}
if (failures.length > 0) {
  for (const failure of failures) {
    process.stderr.write(`FAIL: ${failure}\n`);
  }
  process.exit(1);
}
process.stdout.write(`PASS: dist CSP check (${htmlFiles.length} HTML, ${files.length} files)\n`);
