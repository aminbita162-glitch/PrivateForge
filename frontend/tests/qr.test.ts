import { describe, expect, it } from "vitest";
import { qrSvg } from "../src/lib/qr/render.js";

describe("qrSvg", () => {
  const uri =
    "otpauth://totp/PrivateForge:owner@example.test?secret=JBSWY3DPEHPK3PXP&issuer=PrivateForge";

  it("is deterministic for the same input", () => {
    expect(qrSvg(uri)).toEqual(qrSvg(uri));
  });

  it("produces one rectangle per dark module", () => {
    const { path, dark } = qrSvg(uri);
    expect(path).toMatch(/^M/);
    expect(path).not.toMatch(/[^M0-9hvz -]/);
    expect((path.match(/h1v1h-1z/g) ?? []).length).toBe(dark);
  });

  it("encodes a border", () => {
    const qr = qrSvg("HELLO", 4);
    expect(qr.size).toBeGreaterThan(8);
    expect(qr.dark).toBeGreaterThan(0);
  });

  it("changes with the input", () => {
    expect(qrSvg("one").path).not.toBe(qrSvg("two").path);
  });
});