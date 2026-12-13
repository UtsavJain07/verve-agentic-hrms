import { expect, test } from "@playwright/test";

import { expectAccessible } from "./support";

const HEADLINE = "Every person, one piece of the whole.";
const CHECK_NAMES = ["Web", "API", "Database", "Migrations", "Redis", "Jobs"];

/** What the web app's proxy answers when the API is down. */
const UPSTREAM_DOWN = {
  type: "urn:verve:problem:upstream-unavailable",
  title: "API unavailable",
  status: 502,
  detail: "The web app could not reach the Verve API.",
};

test.describe("landing page", () => {
  test("has the headline and both calls to action", async ({ page }) => {
    await page.goto("/");

    await expect(page.getByRole("heading", { level: 1, name: HEADLINE })).toBeVisible();
    const hero = page.getByRole("region", { name: HEADLINE });
    await expect(hero.getByRole("link", { name: "Open the app" })).toHaveAttribute("href", "/app");
    await expect(hero.getByRole("link", { name: "See system status" })).toHaveAttribute("href", "/status");
    await expect(hero.getByText("AI proposes. People decide.")).toBeVisible();
  });

  test("animates the mosaic once the page has loaded", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("mosaic-background")).toHaveAttribute("data-state", "running");
  });

  test("draws a still mosaic for visitors who prefer reduced motion", async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/");
    await expect(page.getByTestId("mosaic-background")).toHaveAttribute("data-state", "static");
  });
});

test("keeps the chosen theme across a reload", async ({ page }) => {
  await page.goto("/");
  const root = page.locator("html");
  await expect(root).toHaveAttribute("data-theme", "dark");

  // Click the visible label, as a person would; the radio inside it is visually hidden.
  await page.locator("label").filter({ has: page.getByRole("radio", { name: "Light" }) }).click();
  await expect(root).toHaveAttribute("data-theme", "light");

  await page.reload();
  await expect(root).toHaveAttribute("data-theme", "light");
  await expect(page.getByRole("radio", { name: "Light" })).toBeChecked();
});

test.describe("status page", () => {
  test("shows every check by name, all operational when the stack is up", async ({ page }) => {
    await page.goto("/status");

    const banner = page.getByTestId("overall-status");
    await expect(banner).toHaveAttribute("data-state", "operational");
    await expect(banner).toContainText("All systems operational");
    for (const name of CHECK_NAMES) {
      const tile = page.getByTestId(`check-${name.toLowerCase()}`);
      await expect(tile.getByRole("heading", { name, exact: true })).toBeVisible();
      await expect(tile).toContainText("Operational");
    }
  });

  test("explains an unreachable API", async ({ page }) => {
    // Answer every API call the way the proxy does when the API is down.
    await page.route("**/api/proxy/**", (route) =>
      route.fulfill({ status: 502, contentType: "application/problem+json", body: JSON.stringify(UPSTREAM_DOWN) }),
    );
    await page.goto("/status");

    const banner = page.getByTestId("overall-status");
    await expect(banner).toHaveAttribute("data-state", "unreachable");
    await expect(banner.getByRole("heading", { name: "API unreachable" })).toBeVisible();
    await expect(page.getByTestId("check-api")).toContainText("Failing");
    await expect(page.getByTestId("meta-unavailable")).toBeVisible();
  });
});

test("sends a visitor without a session from the app to sign in", async ({ page }) => {
  await page.goto("/app");
  await expect(page).toHaveURL(/\/login\?next=%2Fapp$/);
  await expect(page.getByRole("heading", { level: 1, name: "Step in as anyone." })).toBeVisible();
  await expect(page.getByRole("list", { name: "Demo people" }).getByRole("button")).toHaveCount(5);
});

test.describe("accessibility", () => {
  for (const theme of ["dark", "light"] as const) {
    for (const path of ["/", "/status", "/login"]) {
      test(`${path} has no serious or critical axe violations (${theme} theme)`, async ({ page }) => {
        await page.addInitScript((value) => window.localStorage.setItem("verve-theme", value), theme);
        await page.goto(path);
        await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
        // Live pages are audited once their data has arrived, not while they show skeletons.
        if (path === "/status") {
          await expect(page.getByTestId("overall-status")).not.toHaveAttribute("data-state", "checking");
        }
        if (path === "/login") {
          await expect(page.getByRole("list", { name: "Demo people" })).toBeVisible();
        }
        await expectAccessible(page);
      });
    }
    test(`the careers pages have no serious or critical axe violations (${theme} theme)`, async ({ page }) => {
      await page.addInitScript((value) => window.localStorage.setItem("verve-theme", value), theme);
      await page.goto("/careers");
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      // While React swaps the streamed job list in, a hidden copy of it is briefly in the page too.
      await expect(page.getByTestId("sandbox-notice").filter({ visible: true })).toBeVisible();
      const listing = page.getByTestId("job-card").getByRole("link").first();
      await expect(listing).toBeVisible();
      await expectAccessible(page);

      await listing.click();
      await page.waitForURL(/\/careers\/[0-9a-f-]{36}$/);
      await expect(page.getByTestId("apply-form")).toBeVisible();
      await expectAccessible(page);
    });
  }
});
