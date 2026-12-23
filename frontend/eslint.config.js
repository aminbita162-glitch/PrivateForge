import js from "@eslint/js";
import tseslint from "typescript-eslint";

// R-064: no any, no dangerouslySetInnerHTML, no innerHTML, no style via setAttribute.
// Phase 8 D1: no tokens in localStorage/sessionStorage; the preference store
// (src/lib/storage.ts) is the only allowed localStorage user (docs/SUPPRESSIONS.md).
const forbidden = [
  {
    selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
    message: "dangerouslySetInnerHTML is forbidden (R-064).",
  },
  {
    selector: "AssignmentExpression[left.property.name=/^(innerHTML|outerHTML)$/]",
    message: "innerHTML/outerHTML assignment is forbidden (R-064).",
  },
  {
    selector: "CallExpression[callee.property.name='insertAdjacentHTML']",
    message: "insertAdjacentHTML is forbidden (R-064).",
  },
  {
    selector: "CallExpression[callee.property.name='setAttribute'][arguments.0.value='style']",
    message: "Inline styles via setAttribute are forbidden (R-064).",
  },
  {
    selector: "JSXAttribute[name.name='style']",
    message: "Inline style attributes are forbidden (C10).",
  },
];

const storageBan = [
  {
    selector:
      "MemberExpression[object.property.name=/^(localStorage|sessionStorage)$/], " +
      "MemberExpression[object.name=/^(localStorage|sessionStorage)$/]",
    message:
      "Web storage is forbidden outside src/lib/storage.ts: no tokens may ever be " +
      "persisted (R-064, Phase 8 D1).",
  },
];

export default tseslint.config(
  {
    ignores: [
      "dist/",
      "node_modules/",
      // Vendored QR library (upstream source and its compiled output) is
      // third-party code with its own upstream toolchain (docs/SUPPRESSIONS.md).
      "vendor/",
      "src/lib/qr/qrcodegen.js",
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.strictTypeChecked,
  {
    languageOptions: {
      parserOptions: {
        project: ["./tsconfig.json", "./tsconfig.node.json"],
        tsconfigRootDir: import.meta.dirname,
      },
    },
    rules: {
      "no-restricted-syntax": ["error", ...forbidden, ...storageBan],
      "@typescript-eslint/no-explicit-any": "error",
    },
  },
  {
    // The preference store itself is the sanctioned localStorage user.
    files: ["src/lib/storage.ts"],
    rules: {
      "no-restricted-syntax": ["error", ...forbidden],
    },
  },
  {
    // The service worker is plain JavaScript in the ServiceWorkerScope global
    // scope, shipped verbatim (D6); type-aware rules do not apply to it
    // (docs/SUPPRESSIONS.md).
    files: ["public/sw.js"],
    extends: [tseslint.configs.disableTypeChecked],
    languageOptions: {
      globals: {
        self: "readonly",
        caches: "readonly",
        fetch: "readonly",
        URL: "readonly",
        Request: "readonly",
        Response: "readonly",
        clients: "readonly",
        skipWaiting: "readonly",
        importScripts: "readonly",
      },
    },
  },
  {
    files: ["eslint.config.js"],
    extends: [tseslint.configs.disableTypeChecked],
  },
);