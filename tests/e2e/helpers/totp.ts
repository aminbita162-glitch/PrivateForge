import { createHmac } from "node:crypto";

/** RFC 6238 TOTP codes for the enrollment helper (Phase 8 D7: "test helper
 * generates codes"). Test-only, node:crypto, no dependencies. */

const BASE32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

export function base32Decode(secret: string): Buffer {
  const clean = secret.replaceAll("=", "").replaceAll(" ", "").toUpperCase();
  let bits = 0;
  let value = 0;
  const out: number[] = [];
  for (const char of clean) {
    const idx = BASE32.indexOf(char);
    if (idx === -1) {
      throw new Error("invalid base32 character");
    }
    value = (value << 5) | idx;
    bits += 5;
    if (bits >= 8) {
      bits -= 8;
      out.push((value >>> bits) & 0xff);
    }
  }
  return Buffer.from(out);
}

function hotp(key: Buffer, counter: number): string {
  const buf = Buffer.alloc(8);
  buf.writeBigInt64BE(BigInt(counter));
  const digest = createHmac("sha1", key).update(buf).digest();
  const offset = digest[digest.length - 1]! & 0x0f;
  const code =
    ((digest[offset]! & 0x7f) << 24) |
    ((digest[offset + 1]! & 0xff) << 16) |
    ((digest[offset + 2]! & 0xff) << 8) |
    (digest[offset + 3]! & 0xff);
  return String(code % 1_000_000).padStart(6, "0");
}

/** Current TOTP code (30 s steps); step offset allows the second code. */
export function totp(secret: string, offset = 0): string {
  const counter = Math.floor(Date.now() / 30_000) + offset;
  return hotp(base32Decode(secret), counter);
}

/** Two consecutive codes, oldest first (POST /auth/totp/verify). */
export function consecutiveCodes(secret: string): [string, string] {
  return [totp(secret, 0), totp(secret, 1)];
}