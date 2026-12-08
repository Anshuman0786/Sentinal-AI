import react from "@vitejs/plugin-react";
import { defineConfig, transformWithEsbuild } from "vite";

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
            this.emitFile({
              type: "asset",
              name: "licenses.txt",
              source: result.legalComments,
            });
          }
          return { code: result.code, map: result.map };
        },
      },
      async transformIndexHtml(html) {
        // The entry page has one inline script for the theme before React loads.
        const inlineScript = html.match(/<script>([\s\S]*?)<\/script>/);
        if (inlineScript) {
          const { code } = await transformWithEsbuild(inlineScript[1], "theme.js", {
            minify: true,
          });
          html = html.replace(inlineScript[0], () => `<script>${code.trim()}</script>`);
        }

        // Remove indentation in the static shell while keeping attribute separators.
        return html.split("\n").map((line) => line.trim()).filter(Boolean).join(" ");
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
  },
});
