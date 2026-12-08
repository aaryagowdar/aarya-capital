/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwind from "@tailwindcss/vite";
import { serveDataDir } from "./scripts/serve-data";

/**
 * DECISIONS D2: the terminal is local. There is no hosting layer, no
 * raw.githubusercontent.com fetch, no CDN cache-busting and no polling -
 * `serveDataDir` maps `/data/**` straight onto the repo's `data/` directory
 * on disk, so every read is instant and always fresh.
 *
 * `publicDir` is false on purpose. Pointing it at `../data` would copy the
 * entire trade record into `dist/` on every build; the one artifact that is
 * meant to carry data is `npm run snapshot`, which inlines it deliberately.
 */
export default defineConfig({
  base: "./",
  publicDir: false,
  plugins: [react(), tailwind(), serveDataDir()],
  /**
   * The dep scanner crawls every `.html` under the root by default, and
   * `snapshot/aarya-terminal.html` is a build *output* - one file with the
   * bundle already inlined, which esbuild cannot parse as a source entry.
   * Without this, `npm run snapshot` leaves `npm run dev` failing to start,
   * and the failure looks like a syntax error in the app rather than in a
   * gitignored artifact.
   */
  optimizeDeps: { entries: ["index.html"] },
  server: { watch: { ignored: ["**/snapshot/**", "**/dist/**"] } },
  build: {
    // The snapshot inliner assumes exactly one JS chunk and one CSS file.
    rollupOptions: { output: { inlineDynamicImports: true } },
    assetsInlineLimit: 0,
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./tests/setup.ts"],
    include: ["tests/**/*.test.tsx", "tests/**/*.test.ts"],
  },
});
