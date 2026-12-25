import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import process from "node:process";
import { afterEach, describe, expect, it } from "vitest";

const script = join(import.meta.dirname, "..", "..", "scripts", "check_bundle_speech.mjs");
const dirs: string[] = [];

function passes(files: Record<string, string>): boolean {
  const dir = mkdtempSync(join(tmpdir(), "pf-speech-"));
  dirs.push(dir);
  mkdirSync(join(dir, "assets"));
  for (const [name, content] of Object.entries(files)) {
    writeFileSync(join(dir, name), content);
  }
  try {
    execFileSync(process.execPath, [script, dir], { stdio: "pipe" });
    return true;
  } catch {
    return false;
  }
}

afterEach(() => {
  for (const dir of dirs.splice(0)) {
    rmSync(dir, { recursive: true, force: true });
  }
});

describe("check_bundle_speech.mjs", () => {
  it("accepts recording and local voices", () => {
    expect(
      passes({ "index.html": "<html></html>", "assets/a.js": "new MediaRecorder(s);speechSynthesis" }),
    ).toBe(true);
  });

  it.each([
    ["the interface", "assets/a.js", "new SpeechRecognition()"],
    ["the prefixed interface", "assets/a.js", "new window.webkitSpeechRecognition()"],
    ["a string", "assets/a.js", 'window["SpeechRecognition"]'],
    ["a string in two parts", "assets/a.js", 'window["Speech"+"Recognition"]'],
    ["another case", "assets/a.js", "speechrecognition"],
    ["a comment in the page", "index.html", "<!-- SpeechRecognition -->"],
    ["a source map", "assets/a.js.map", "webkitSpeechRecognition"],
  ])("rejects %s", (_name, file, content) => {
    expect(passes({ "assets/a.js": "x", "index.html": "<html></html>", [file]: content })).toBe(false);
  });

  it("does not pass without a build", () => {
    expect(passes({})).toBe(false);
  });
});
