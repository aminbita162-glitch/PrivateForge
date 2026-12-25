#!/usr/bin/env node
// Speech gate over the built bundle (Phase 14 D4, G37, ADR-015): the recognizer of the
// browser sends the microphone to a vendor, so its name may not occur anywhere, not even
// in a comment, a string or a source map. Any occurrence fails.
// Usage: node scripts/check_bundle_speech.mjs <dist-dir>
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import process from "node:process";

const dir = process.argv[2];
if (!dir) {
  process.stderr.write("usage: check_bundle_speech.mjs <dist-dir>\n");
  process.exit(2);
}

// Covers SpeechRecognition, webkitSpeechRecognition and the names built from them,
// also when a string is cut in two: "Speech" + "Recognition".
const FORBIDDEN = /speech["'`\s+]*recognition/i;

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
if (!files.some((file) => file.endsWith(".js"))) {
  process.stderr.write(`FAIL: no script in ${dir}; build the frontend first\n`);
  process.exit(1);
}

const hits = files.filter((file) => FORBIDDEN.test(readFileSync(file, "latin1")));
for (const file of hits) {
  process.stderr.write(`FAIL: ${file}: speech recognition of the browser is forbidden\n`);
}
if (hits.length > 0) {
  process.exit(1);
}
process.stdout.write(`PASS: no browser speech recognition in ${String(files.length)} files\n`);
