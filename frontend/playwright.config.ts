import { defineConfig, devices } from "@playwright/test";

/**
 * Browser smoke tests. They run against a web app that is already up: the
 * whole stack (`make up`, then `make e2e`) or a local `pnpm build && pnpm start`.
 * E2E_BASE_URL says where it is.
 */
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  // Two browsers at a time keeps a laptop responsive while the stack runs beside it.
  workers: 2,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    // An action that cannot happen (its element covered, hidden or missing) fails after 30 s
    // instead of using up the whole test's time, so the failure names the step.
    actionTimeout: 30_000,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
