import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      // The same "@/…" import alias as tsconfig.json.
      "@": fileURLToPath(new URL("./src", import.meta.url)),
      // Next.js swaps this marker package for an empty module on the server; tests run server code, so they do too.
      "server-only": fileURLToPath(new URL("./node_modules/server-only/empty.js", import.meta.url)),
    },
  },
  test: {
    // A browser-like DOM by default; tests that need Node's own fetch classes opt into "node".
    environment: "jsdom",
    include: ["tests/**/*.test.{ts,tsx}"],
    setupFiles: ["tests/setup.ts"],
    // Longer than the setup's 5-second wait for the page, so a test that waits too long reports
    // what it was waiting for instead of a bare timeout.
    testTimeout: 20_000,
    restoreMocks: true,
    unstubGlobals: true,
    unstubEnvs: true,
  },
});
