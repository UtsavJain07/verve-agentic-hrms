import { defineConfig, devices } from "@playwright/test";

/** The journeys that talk to Vera: J7 and J8. */
const VERA_JOURNEYS = /j[78]-vera-[a-z-]+\.spec\.ts$/;
const J7 = /j7-vera-[a-z-]+\.spec\.ts$/;
const J8 = /j8-vera-[a-z-]+\.spec\.ts$/;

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
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"] }, testIgnore: VERA_JOURNEYS },
    // Vera's journeys start once every other spec has finished, and run one after the other in file
    // order. Their model calls are recorded and replayed against the data the stack holds: J3 books
    // casual leave for Priya too, and J7 files Priya's leave and notifies Arjun, whom J8 signs in
    // as, so no other journey may change that data while one of them runs.
    { name: "vera", use: { ...devices["Desktop Chrome"] }, testMatch: J7, dependencies: ["chromium"] },
    { name: "vera-j8", use: { ...devices["Desktop Chrome"] }, testMatch: J8, dependencies: ["vera"] },
  ],
});
