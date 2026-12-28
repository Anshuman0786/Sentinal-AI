/// <reference types="vitest" />
import { createHash } from "node:crypto";
import { writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig, transformWithEsbuild } from "vite";

const __dirname = dirname(fileURLToPath(import.meta.url));
let inlineScriptHash = "";
const API_TARGET = process.env.VITE_DEV_API_TARGET || "http://localhost:8000";

export default defineConfig({
  plugins: [
    react(),
    {
      name: "minify-dashboard-assets",
      apply: "build",
      renderChunk: {
        order: "post",
        async handler(code, chunk) {
          const result = await transformWithEsbuild(code, chunk.fileName, {
            legalComments: "external",
            minify: true,
            supported: { "template-literal": false },
            sourcemap: true,
          });
          if (result.legalComments) {
            this.emitFile({ type: "asset", name: "licenses.txt", source: result.legalComments });
          }
          return { code: result.code, map: result.map };
        },
      },
      closeBundle() {
        // Read by the Dockerfile to pin the script hash in the nginx CSP header.
        if (inlineScriptHash) writeFileSync(resolve(__dirname, "dist/csp-inline-hash.txt"), inlineScriptHash);
      },
      async transformIndexHtml(html) {
        // The entry page has one inline script for the theme before React loads.
        const inlineScript = html.match(/<script>([\s\S]*?)<\/script>/);
        if (inlineScript) {
          const { code } = await transformWithEsbuild(inlineScript[1], "theme.js", { minify: true });
          const minified = code.trim();
          html = html.replace(inlineScript[0], () => `<script>${minified}</script>`);
          // Its hash goes into the Content-Security-Policy so no 'unsafe-inline' is needed for scripts.
          const hash = createHash("sha256").update(minified).digest("base64");
          inlineScriptHash = `sha256-${hash}`;
        }
        // Remove indentation in the static shell while keeping attribute separators.
        return html
          .split("\n")
          .map((line) => line.trim())
          .filter(Boolean)
          .join(" ");
      },
    },
  ],
  build: {
    minify: "esbuild",
    cssMinify: "esbuild",
  },
  esbuild: {
    supported: { "template-literal": false },
  },
  server: {
    port: 5173,
    host: true,
    // Same-origin API in development, as in production behind nginx.
    proxy: { "/api": { target: API_TARGET, changeOrigin: false } },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: false,
  },
});
