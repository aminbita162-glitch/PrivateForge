import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vitest/config";

// Strict-CSP friendly build (C10): no source maps, no inlined assets, a manifest
// for asset verification and no module-preload polyfill.
export default defineConfig({
  plugins: [tailwindcss()],
  build: {
    sourcemap: false,
    assetsInlineLimit: 0,
    manifest: true,
    modulePreload: { polyfill: false },
    outDir: "dist",
    emptyOutDir: true,
  },
  test: {
    environment: "node",
    include: ["tests/**/*.test.{ts,tsx}"],
    coverage: {
      // A5: the critical frontend logic (stream parser, markdown sanitization,
      // csrf client) must stay >= 85% line and branch covered.
      provider: "v8",
      reporter: ["text", "json-summary"],
      include: [
        "src/lib/sse/**",
        "src/lib/csrf.ts",
        "src/lib/markdown/**",
        "src/lib/storage.ts",
        "src/lib/qr/render.ts",
      ],
      thresholds: {
        lines: 85,
        branches: 85,
        functions: 85,
        statements: 85,
      },
    },
  },
});
