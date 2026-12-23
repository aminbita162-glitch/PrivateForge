/** QR rendering for TOTP enrollment (Phase 8 D3): the otpauth provisioning URI
 * of `POST /auth/totp/enroll` drawn as an SVG path with the vendored generator
 * (src/lib/qr/qrcodegen.ts). No remote service is ever contacted. */

import { qrcodegen } from "./qrcodegen.js";

export interface QrSvg {
  /** One `M x y h1v1h-1z` rectangle per dark module. */
  path: string;
  /** Edge length in modules (quiet border included). */
  size: number;
  /** Number of dark modules. */
  dark: number;
}

/** Encode `text` into an SVG path string plus its geometry. */
export function qrSvg(text: string, border = 4): QrSvg {
  const qr = qrcodegen.QrCode.encodeText(text, qrcodegen.QrCode.Ecc.MEDIUM);
  const size = qr.size + border * 2;
  const parts: string[] = [];
  let dark = 0;
  for (let y = 0; y < qr.size; y++) {
    for (let x = 0; x < qr.size; x++) {
      if (qr.getModule(x, y)) {
        parts.push(`M${String(x + border)} ${String(y + border)}h1v1h-1z`);
        dark += 1;
      }
    }
  }
  return { path: parts.join(""), size, dark };
}