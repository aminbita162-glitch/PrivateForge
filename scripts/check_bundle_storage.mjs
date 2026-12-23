#!/usr/bin/env node
// Bundle storage audit (Phase 8 D1): the built bundle must never USE
// sessionStorage, never mention the session cookie, and keep localStorage to
// the preference store alone. Keyword strings inside highlight.js language
// grammars are data, not usage, so usage patterns are what is counted.
// Raising the bound is an owner decision.
// Usage: node scripts/check_bundle_storage.mjs <dist-dir>
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import process from "node:process";

const dir = process.argv[2];
if (!dir) {
  process.stderr.write("usage: check_bundle_storage.mjs <dist-dir>\n");
  process.exit(2);
}

const MAX_LOCAL_STORAGE_USES = 3;
// Member usage like `sessionStorage.getItem(` / `localStorage.setItem(`; the
// bare identifier followed by a dot (not a keyword string in a grammar).
const SESSION_USE = /\bsessionStorage\s*\.\s*[\w$]+\s*\(/g;
const LOCAL_USE = /\blocalStorage\s*\.\s*[\w$]+\s*\(/g;

function walk(path) {
  return readdirSync(path).flatMap((name) => {
    const full = join(path, name);
    return statSync(full).isDirectory() ? walk(full) : [full];
  });
}

let files;
try {
  files = walk(dir);
} catch {
  process.stderr.write(`FAIL: cannot read ${dir}\n`);
  process.exit(1);
}

const failures = [];
let localStorageUses = 0;
for (const file of files.filter((f) => f.endsWith(".js"))) {
  const text = readFileSync(file, "utf8");
  if (SESSION_USE.test(text)) {
    failures.push(`${file}: sessionStorage use in the bundle`);
  }
  localStorageUses += (text.match(LOCAL_USE) ?? []).length;
  if (/__Host-sid/.test(text)) {
    failures.push(`${file}: session cookie name in the bundle`);
  }
}
if (localStorageUses > MAX_LOCAL_STORAGE_USES) {
  failures.push(
    `bundle uses localStorage ${String(localStorageUses)} times (bound ${String(MAX_LOCAL_STORAGE_USES)}); ` +
      "only the preference store may use it",
  );
}

if (failures.length > 0) {
  for (const failure of failures) {
    process.stderr.write(`FAIL: ${failure}\n`);
  }
  process.exit(1);
}
process.stdout.write(
  `PASS: no sessionStorage use, no session cookie, ` +
    `<= ${String(MAX_LOCAL_STORAGE_USES)} localStorage uses\n`,
);