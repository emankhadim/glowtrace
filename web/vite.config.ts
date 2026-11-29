import { defineConfig } from "vitest/config";
import { viteSingleFile } from "vite-plugin-singlefile";

// Builds ONE self-contained index.html into the Python package, so
// `glowtrace serve`, GitHub Pages and the pip wheel all ship the same file.
export default defineConfig({
  plugins: [viteSingleFile()],
  build: {
    outDir: "../glowtrace/static",
    emptyOutDir: false,
    target: "es2022",
  },
  test: { environment: "jsdom" },
});
