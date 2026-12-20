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
  },
});
