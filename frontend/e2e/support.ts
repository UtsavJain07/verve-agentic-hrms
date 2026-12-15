import AxeBuilder from "@axe-core/playwright";
import { expect, type Browser, type BrowserContext, type Locator, type Page } from "@playwright/test";

/** The demo people, as the role picker offers them. */
export type Persona = "priya" | "arjun" | "meera" | "rohan" | "kabir";

/**
 * 10:00 on 1 June 2027 in India, after 31 March 2027, the last day the payroll
 * rules cover. A browser whose clock reads it shows that pages take "today"
 * from the API's clock (frozen at the anchor date on the stack the journeys
 * run on), never from the browser's.
 */
export const AFTER_THE_PAYROLL_RULES = new Date("2027-06-01T10:00:00+05:30");

/**
 * A new browser context whose clock reads `time` for as long as it is open.
 * Only the date stands still: timers, animations and the network keep real time.
 */
export async function newContextAt(browser: Browser, time: Date): Promise<BrowserContext> {
  const context = await browser.newContext();
  await context.clock.setFixedTime(time);
  return context;
}

/**
 * Brings a page to rest before it is audited: scrolls through it so every
 * scroll-driven reveal has played, then ends the short timed animations
 * (entrances and fades) until a frame passes with none left running. An
 * animation can start after the scroll, for one when a tile's entrance
 * restarts as reduced motion takes effect, so ending them, rather than waiting
 * for the ones running at one moment, is what makes the audit see every
 * element at rest. Endless ones, such as the glow on Vera's tile, and the
 * status page's 10-second poll bar are left alone.
 */
export async function settle(page: Page) {
  await page.evaluate(async () => {
    const nextFrame = () => new Promise((resolve) => requestAnimationFrame(resolve));
    for (let y = 0; y <= document.documentElement.scrollHeight; y += window.innerHeight / 2) {
      window.scrollTo(0, y);
      await nextFrame();
    }
    window.scrollTo(0, 0);
    const running = () =>
      document
        .getAnimations()
        .filter((animation) => animation.timeline instanceof DocumentTimeline)
        .filter((animation) => animation.playState === "running")
        .filter((animation) => Number(animation.effect?.getComputedTiming().endTime) <= 3_000);
    for (let round = 0; round < 10; round += 1) {
      await nextFrame();
      await nextFrame();
      const short = running();
      if (short.length === 0) return;
      for (const animation of short) animation.finish();
    }
  });
}

/** Fails the test if axe finds a serious or critical WCAG 2.2 AA problem on the page as it is now. */
export async function expectAccessible(page: Page) {
  await settle(page);
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  const blocking = violations.filter(({ impact }) => impact === "serious" || impact === "critical");
  expect(blocking.map(({ id, nodes }) => ({ id, targets: nodes.map((node) => node.target.join(" ")) }))).toEqual([]);
}

/**
 * Audits the page in the dark theme and then the light one, with motion
 * reduced first, so nothing is caught halfway through an animation. The
 * theme is switched on the page itself (the stylesheet keys every colour on
 * it). Afterwards the page is dark again and moves as it normally would.
 */
export async function expectAccessibleInBothThemes(page: Page) {
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const theme of ["dark", "light"] as const) {
    await page.evaluate((value) => {
      document.documentElement.dataset.theme = value;
    }, theme);
    await expectAccessible(page);
  }
  await page.evaluate(() => {
    document.documentElement.dataset.theme = "dark";
  });
  await page.emulateMedia({ reducedMotion: null });
}

/**
 * Signs in by choosing `persona` in the role picker on the sign-in page the
 * browser is on (or opens it first), and waits to arrive in the app.
 * Returns the person's name as the card shows it.
 */
export async function chooseDemoPerson(page: Page, persona: Persona): Promise<string> {
  if (!new URL(page.url(), "http://placeholder").pathname.startsWith("/login")) {
    await page.goto("/login");
  }
  // While the page streams in, a hidden copy of the cards can sit in the page for a moment (the
  // server's version, waiting to be swapped in), so only the visible card counts.
  const card = page.getByTestId(`persona-${persona}`).filter({ visible: true });
  await expect(card).toBeEnabled();
  // The card ends with "as <name>" for screen readers.
  const name = /as (.+)$/.exec((await card.textContent()) ?? "")?.[1]?.trim() ?? "";
  await card.click();
  await page.waitForURL((url) => url.pathname.startsWith("/app"));
  return name;
}

/**
 * Opens Vera's drawer from the app page the browser is on with the keyboard
 * shortcut (⌘J on a Mac, Ctrl+J elsewhere), and returns the drawer once its
 * message box is ready. On /app/vera itself the shortcut focuses the page's
 * own message box instead, so call it from any other app page.
 */
export async function openVera(page: Page): Promise<Locator> {
  // The shortcut works once the launcher's script has attached it, which the launcher marks.
  await expect(page.getByTestId("copilot-launcher")).toHaveAttribute("data-shortcut", "ready");
  await page.keyboard.press("ControlOrMeta+KeyJ");
  const drawer = page.getByRole("dialog", { name: "Vera" });
  await expect(drawer.getByTestId("vera-composer-drawer")).toBeVisible();
  return drawer;
}
