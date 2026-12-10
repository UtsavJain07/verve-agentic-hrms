import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const HEADLINE = "Every person, one piece of the whole.";
const CHECK_NAMES = ["Web", "API", "Database", "Migrations", "Redis"];

/** What the web app's proxy answers when the API is down. */
const UPSTREAM_DOWN = {
  type: "urn:verve:problem:upstream-unavailable",
  title: "API unavailable",
  status: 502,
  detail: "The web app could not reach the Verve API.",
};

/**
 * Brings a page to rest before it is audited: scrolls through it so every
 * scroll-driven reveal has played, then waits for the short timed animations
 * (entrances and fades). Endless ones, such as the glow on Vera's tile, and
 * the status page's 10-second poll bar are not waited for.
 */
async function settle(page: Page) {
  await page.evaluate(async () => {
    const nextFrame = () => new Promise((resolve) => requestAnimationFrame(resolve));
    for (let y = 0; y <= document.documentElement.scrollHeight; y += window.innerHeight / 2) {
      window.scrollTo(0, y);
      await nextFrame();
    }
    await Promise.all(
      document
        .getAnimations()
        .filter((animation) => animation.timeline instanceof DocumentTimeline)
        .filter((animation) => Number(animation.effect?.getComputedTiming().endTime) <= 3_000)
        .map((animation) => animation.finished.catch(() => undefined)),
    );
  });
}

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

test.describe("accessibility", () => {
  for (const theme of ["dark", "light"] as const) {
    for (const path of ["/", "/status", "/app"]) {
      test(`${path} has no serious or critical axe violations (${theme} theme)`, async ({ page }) => {
        await page.addInitScript((value) => window.localStorage.setItem("verve-theme", value), theme);
        await page.goto(path);
        await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
        // Live pages are audited once their data has arrived, not while they show skeletons.
        if (path === "/status") {
          await expect(page.getByTestId("overall-status")).not.toHaveAttribute("data-state", "checking");
        }
        if (path === "/app") {
          await expect(page.getByTestId("compact-health")).not.toHaveAttribute("data-state", "checking");
        }
        await settle(page);

        const { violations } = await new AxeBuilder({ page })
          .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
          .analyze();
        const blocking = violations.filter(({ impact }) => impact === "serious" || impact === "critical");
        expect(
          blocking.map(({ id, nodes }) => ({ id, targets: nodes.map((node) => node.target.join(" ")) })),
        ).toEqual([]);
      });
    }
  }
});
