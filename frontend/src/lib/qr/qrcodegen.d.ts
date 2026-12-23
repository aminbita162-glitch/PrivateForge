/** Type declarations of the vendored QR generator (frontend/vendor/qrcodegen.ts,
 * compiled to qrcodegen.js). Only the surface the app uses is declared; the
 * nesting mirrors the runtime: Ecc lives on the QrCode constructor. */

export declare namespace qrcodegen {
  namespace QrCode {
    /** Error correction level of a QR Code symbol. */
    type Ecc = { readonly ordinal: number; readonly formatBits: number };
    const Ecc: {
      readonly LOW: Ecc;
      readonly MEDIUM: Ecc;
      readonly QUARTILE: Ecc;
      readonly HIGH: Ecc;
    };
  }

  /** A QR Code symbol: an immutable square grid of dark and light modules. */
  class QrCode {
    /** Encode text at the given error correction level. */
    static encodeText(text: string, ecl: QrCode.Ecc): QrCode;
    /** Edge length of the symbol in modules. */
    readonly size: number;
    /** True when the module at (x, y) is dark; false when light or out of range. */
    getModule(x: number, y: number): boolean;
  }
}