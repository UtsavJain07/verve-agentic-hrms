import { expect, test } from "@playwright/test";

import { chooseDemoPerson, expectAccessible, openVera } from "./support";

const HEADLINE = "Every person, one piece of the whole.";
const CHECK_NAMES = ["Web", "API", "Database", "Migrations", "Redis", "Jobs"];

/** A run id no run has, for the Run Inspector's "not found" state. */
const UNKNOWN_RUN = "0193a7c2-0000-7000-8000-0000000000ff";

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

test("shows the copyright notice, linked to the licence, on the public pages and in the app", async ({ page }) => {
  const notice = { name: "© 2026 Utsav Jain. All rights reserved.", exact: true };
  const licence = "https://github.com/UtsavJain07/verve-agentic-hrms/blob/main/LICENSE";

  await page.goto("/");
  await expect(page.getByRole("contentinfo").getByRole("link", notice)).toHaveAttribute("href", licence);

  await chooseDemoPerson(page, "arjun");
  const footer = page.getByRole("contentinfo");
  await expect(footer.getByRole("link", notice)).toHaveAttribute("href", licence);
  // Below the fold: the app's page fills the viewport under the topbar before the footer starts.
  const top = (await footer.boundingBox())?.y ?? 0;
  expect(top).toBeGreaterThanOrEqual(page.viewportSize()?.height ?? Number.POSITIVE_INFINITY);
});

test.describe("Vera", () => {
  test("opens from the keyboard on any app page, and on its own pages", async ({ page }) => {
    await chooseDemoPerson(page, "priya");
    const drawer = await openVera(page);
    await page.keyboard.press("Escape");
    await expect(drawer).toBeHidden();

    await page.goto("/app/vera");
    await expect(page.getByRole("heading", { level: 1, name: "Vera" })).toBeVisible();
    await expect(page.getByTestId("vera-composer-page")).toBeVisible();

    await page.goto("/app/vera/runs");
    await expect(page.getByRole("heading", { level: 1, name: "Runs" })).toBeVisible();
    // Once loaded, the list shows Priya's runs, or its empty state when Priya has asked Vera nothing.
    const runs = page.getByTestId("runs-list");
    await expect(runs.getByTestId("run-row").or(runs.getByTestId("runs-empty")).first()).toBeVisible();

    await page.goto(`/app/vera/runs/${UNKNOWN_RUN}`);
    await expect(page.getByRole("heading", { level: 1, name: "Run Inspector" })).toBeVisible();
    await expect(page.getByTestId("run-missing")).toBeVisible();
  });
});

test.describe("insight pages", () => {
  test("Analytics and the AI tabs of a job open for HR", async ({ page }) => {
    await chooseDemoPerson(page, "meera");
    await expect(page.locator('nav[aria-label="Main"] a[href="/app/analytics"]').first()).toBeAttached();
    await page.goto("/app/analytics");
    await expect(page.getByRole("heading", { level: 1, name: "Analytics" })).toBeVisible();

    await page.goto("/app/recruiting");
    await page.getByTestId("job-card").getByRole("link", { name: "Senior Backend Engineer", exact: true }).first().click();
    const jobPages = page.getByRole("navigation", { name: "Job pages" });
    for (const name of ["Rubric", "Screening", "Fairness"]) {
      const tab = jobPages.getByRole("link", { name, exact: true });
      await tab.click();
      await expect(tab).toHaveAttribute("aria-current", "page");
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    }
  });

  test("an employee gets a polite refusal on Analytics and no link to it", async ({ page }) => {
    await chooseDemoPerson(page, "priya");
    await expect(page.locator('a[href="/app/analytics"]')).toHaveCount(0);
    await page.goto("/app/analytics");
    // Streaming can briefly keep a hidden copy of the refusal in the page, so these look only at what is shown.
    await expect(page.getByRole("heading", { name: "This page is not part of your role" })).toBeVisible();
    await expect(page.getByText("Analytics is for managers, HR and admins.").filter({ visible: true })).toBeVisible();
    await expect(page.getByRole("link", { name: "Back to the Command Center" })).toBeVisible();
    // The question box is for those who may ask: once its code has loaded, an employee gets nothing there.
    await expect(page.getByText("Loading the question box")).toHaveCount(0);
    await expect(page.getByTestId("ask-data")).toHaveCount(0);
  });
});

test.describe("Quality", () => {
  test("opens for HR, and a link to an unknown run says so", async ({ page }) => {
    await chooseDemoPerson(page, "rohan");
    await expect(page.locator('nav[aria-label="Main"] a[href="/app/admin/quality"]').first()).toBeAttached();
    await page.goto("/app/admin/quality");
    await expect(page.getByRole("heading", { level: 1, name: "Quality" })).toBeVisible();
    // Streaming can briefly keep a hidden copy in the page, so these look only at what is shown.
    await expect(page.getByTestId("quality-overview").filter({ visible: true })).toBeVisible();

    await page.goto(`/app/admin/quality/runs/${UNKNOWN_RUN}`);
    await expect(page.getByRole("heading", { level: 1, name: "Evaluation run" })).toBeVisible();
    await expect(page.getByTestId("eval-run-missing").filter({ visible: true })).toBeVisible();
  });

  test("an employee gets a polite refusal on Quality and no link to it", async ({ page }) => {
    await chooseDemoPerson(page, "priya");
    await expect(page.locator('a[href="/app/admin/quality"]')).toHaveCount(0);
    await page.goto("/app/admin/quality");
    await expect(page.getByRole("heading", { name: "This page is not part of your role" })).toBeVisible();
    await expect(page.getByText("Quality is for the people who look after the AI features.").filter({ visible: true })).toBeVisible();
    await expect(page.getByTestId("quality-overview")).toHaveCount(0);
  });
});

test.describe("AI connections", () => {
  for (const persona of ["priya", "arjun", "meera", "rohan", "kabir"] as const) {
    test(`${persona} finds it in the account menu and the page opens`, async ({ page }) => {
      await chooseDemoPerson(page, persona);
      await page.getByRole("button", { name: /account menu for/ }).click();
      const link = page.getByRole("link", { name: "AI connections", exact: true });
      await expect(link).toHaveAttribute("href", "/app/settings/ai-connections");
      await link.click();
      await page.waitForURL("**/app/settings/ai-connections");
      await expect(page.getByRole("heading", { level: 1, name: "AI connections" })).toBeVisible();
    });
  }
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
