import { expect, test, type Locator, type Page } from "@playwright/test";

import { chooseDemoPerson, expectAccessibleInBothThemes } from "./support";

/*
 * The policy library, from an upload to a scheduled second version, with
 * three people signed in at once.
 *
 * Meera (HR) uploads a desk booking policy, a Markdown file built here,
 * watches its four reading stages play out to Ready, opens it, looks at it
 * the way search sees it (the passage overlay) and publishes it. Priya's
 * library lists the new policy and not the manager handbook, which is for
 * managers only; Arjun's lists the handbook. Meera then uploads a second
 * version that takes effect after today, publishes it, and the policy shows
 * it as scheduled. The library, the upload drawer and the policy's page are
 * audited with axe in both themes.
 *
 * The files are the same on every run, so the embeddings come from the
 * recordings. A policy can be archived but never deleted, so a second run
 * on the same stack stops at once and asks for a fresh one.
 */

const TITLE = "Desk booking policy";
const HANDBOOK = "Manager handbook";

const VERSION_ONE = [
  "# Desk booking policy",
  "",
  "This policy explains how to book a desk at any office. It applies to everyone who works from an office.",
  "",
  "## Booking a desk",
  "",
  "- Book a desk up to 14 days ahead in the desk planner.",
  "- Cancel a booking you no longer need by 10:00 on the day, so a colleague can take the desk.",
  "- A desk left empty until 11:00 is released for others.",
  "",
  "## Desk zones",
  "",
  "| Zone | Floor | What it is for |",
  "| --- | --- | --- |",
  "| Quiet | 3 | Focused work, no calls |",
  "| Team | 4 | Work with your team nearby |",
  "| Visitors | 1 | Guests and people visiting from another office |",
  "",
  "## Questions",
  "",
  "Questions about desks go to the workplace team.",
  "",
].join("\n");

const VERSION_TWO = VERSION_ONE.replace("up to 14 days ahead", "up to 21 days ahead").replace(
  "Questions about desks go to the workplace team.",
  "Questions about desks go to the workplace team. Lockers for the day are on every floor.",
);

/* The API, through the web app's proxy, as the page's signed-in person. */

async function apiGet<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`/api/proxy${path}`);
  expect(response.ok(), `GET ${path} answered ${response.status()}`).toBe(true);
  return (await response.json()) as T;
}

/** The first day of the month after `today` ("YYYY-MM-DD"): a date after today, whatever today is. */
function firstOfNextMonth(today: string): string {
  const year = Number(today.slice(0, 4));
  const month = Number(today.slice(5, 7));
  return month === 12 ? `${year + 1}-01-01` : `${year}-${String(month + 1).padStart(2, "0")}-01`;
}

/** Stops the run before it changes anything when an earlier run already uploaded the policy. */
async function expectNoDeskPolicy(page: Page) {
  for (const include of ["drafts", "archived"]) {
    const { items } = await apiGet<{ items: { title: string }[] }>(page, `/knowledge/documents?q=${encodeURIComponent(TITLE)}&include=${include}`);
    if (items.some((item) => item.title === TITLE)) {
      throw new Error(`"${TITLE}" is already in the library from an earlier run: reset the stack and run again.`);
    }
  }
}

function markdownFile(name: string, text: string) {
  return { name, mimeType: "text/markdown", buffer: Buffer.from(text, "utf8") };
}

/** Waits for the drawer's pipeline to finish reading: Ready, with every stage done (Embed may be keyword-only without vectors). */
async function expectReady(drawer: Locator) {
  const pipeline = drawer.getByTestId("pipeline");
  await expect(pipeline).toBeVisible();
  await expect(pipeline).toHaveAttribute("data-status", "indexed", { timeout: 90_000 });
  const stages = pipeline.getByRole("listitem");
  await expect(stages).toHaveCount(4);
  for (const stage of ["parse", "chunk", "index"]) {
    await expect(pipeline.locator(`[data-stage="${stage}"]`)).toHaveAttribute("data-state", "done");
  }
  await expect(pipeline.locator('[data-stage="embed"]')).toHaveAttribute("data-state", /^(done|partial)$/);
}

/**
 * Publishes from the open drawer, which asks no second time (it has just
 * said what publishing does), and waits for the note that says where the
 * version stands now.
 */
async function publishFrom(drawer: Locator, standing: "In force" | "Scheduled") {
  const publish = drawer.getByRole("button", { name: "Publish", exact: true });
  await publish.click();
  await expect(drawer.getByTestId("published-note")).toContainText(standing);
  await expect(publish).toHaveCount(0);
}

/** The library's tile for `title`, once the library has loaded. */
function tileOf(page: Page, title: string): Locator {
  return page.getByTestId("policy-tile").filter({ has: page.getByRole("heading", { level: 2, name: title, exact: true }) });
}

async function openLibrary(page: Page) {
  await page.goto("/app/knowledge");
  await expect(page.getByRole("heading", { level: 1, name: "Policies" })).toBeVisible();
  await expect(page.getByTestId("policy-tile").first()).toBeVisible({ timeout: 15_000 });
}

test("Meera uploads a policy, watches it read and publishes it; each library shows what its reader may read; a second version is scheduled", async ({ browser }) => {
  test.setTimeout(360_000);
  const meeraContext = await browser.newContext();
  const priyaContext = await browser.newContext();
  const arjunContext = await browser.newContext();
  const meera = await meeraContext.newPage();
  const priya = await priyaContext.newPage();
  const arjun = await arjunContext.newPage();

  try {
    await chooseDemoPerson(meera, "meera");
    await expectNoDeskPolicy(meera);
    const { clock } = await apiGet<{ clock: { today: string } }>(meera, "/meta");

    // The library, in both themes, then the upload drawer.
    await openLibrary(meera);
    await expect(tileOf(meera, TITLE)).toHaveCount(0);
    await expectAccessibleInBothThemes(meera);
    await meera.getByRole("button", { name: "Upload policy" }).first().click();
    let drawer = meera.getByRole("dialog", { name: "Upload a policy" });
    await expect(drawer).toBeVisible();
    await expectAccessibleInBothThemes(meera);

    // Choosing the file fills in its title; the policy is for everyone, in force from today.
    await drawer.getByLabel("File", { exact: true }).setInputFiles(markdownFile("desk-booking-policy.md", VERSION_ONE));
    await expect(drawer.getByLabel("Title", { exact: true })).toHaveValue(TITLE);
    await drawer.getByLabel("Category", { exact: true }).selectOption({ label: "Offices" });
    await expect(drawer.getByLabel("In force from", { exact: true })).toHaveValue(clock.today);
    await drawer.getByRole("button", { name: "Upload", exact: true }).click();

    // The pipeline plays every stage and reaches Ready.
    await expectReady(drawer);
    await expectAccessibleInBothThemes(meera);
    await drawer.getByRole("link", { name: "Open the document" }).click();
    await meera.waitForURL(/\/app\/knowledge\/[0-9a-f-]{36}(\?.*)?$/);
    const policyUrl = new URL(meera.url());

    // The policy's page: its text, then the passages search cut it into.
    await expect(meera.getByRole("heading", { level: 1, name: TITLE })).toBeVisible();
    const body = meera.getByTestId("document-body");
    await expect(body.getByRole("heading", { level: 2 }).first()).toBeVisible();
    await expect(body.getByRole("table")).toHaveCount(1);
    const overlay = meera.getByRole("button", { name: "See it the way search sees it" });
    await overlay.click();
    await expect(overlay).toHaveAttribute("aria-pressed", "true");
    await expect(body).toHaveAttribute("data-overlay", "true");
    const tiles = body.getByTestId("passage-tile");
    await expect(tiles.first()).toBeVisible();
    await tiles.first().focus();
    await expect(meera.getByRole("tooltip")).toContainText(TITLE);
    await meera.keyboard.press("Escape");
    await expect(meera.getByRole("tooltip")).toHaveCount(0);
    await expectAccessibleInBothThemes(meera);

    // Meera publishes it from the page, which asks first.
    await meera.getByRole("button", { name: "Publish", exact: true }).click();
    const confirm = meera.getByRole("alertdialog");
    await expect(confirm).toBeVisible();
    await confirm.getByRole("button", { name: "Publish", exact: true }).click();
    await expect(confirm).toBeHidden();
    await expect(meera.getByRole("button", { name: "Publish", exact: true })).toHaveCount(0);
    await expect(meera.getByTestId("viewer-header").locator('[data-role="in-force"]').first()).toBeVisible();

    // Priya's library lists the new policy, and not the handbook for managers.
    await chooseDemoPerson(priya, "priya");
    await openLibrary(priya);
    await expect(tileOf(priya, TITLE)).toBeVisible();
    await expect(tileOf(priya, HANDBOOK)).toHaveCount(0);
    await expect(priya.getByRole("button", { name: "Upload policy" })).toHaveCount(0);

    // Arjun, a manager, finds the handbook in theirs.
    await chooseDemoPerson(arjun, "arjun");
    await openLibrary(arjun);
    await expect(tileOf(arjun, HANDBOOK)).toBeVisible();
    await expect(tileOf(arjun, TITLE)).toBeVisible();

    // Meera uploads a second version that takes effect after today, and publishes it: it is scheduled.
    await meera.goto(policyUrl.pathname);
    await expect(meera.getByRole("heading", { level: 1, name: TITLE })).toBeVisible();
    await meera.getByRole("button", { name: "Upload a new version" }).click();
    drawer = meera.getByRole("dialog", { name: "Upload a new version" });
    await expect(drawer).toBeVisible();
    await drawer.getByLabel("File", { exact: true }).setInputFiles(markdownFile("desk-booking-policy-v2.md", VERSION_TWO));
    await drawer.getByLabel("In force from", { exact: true }).fill(firstOfNextMonth(clock.today));
    await drawer.getByLabel("What changed (optional)").fill("Desks can be booked further ahead, and lockers are mentioned.");
    await drawer.getByRole("button", { name: "Upload", exact: true }).click();
    await expectReady(drawer);
    await publishFrom(drawer, "Scheduled");
    await expectAccessibleInBothThemes(meera);
    // The footer's Close, after the one in the drawer's corner.
    await drawer.getByRole("button", { name: "Close", exact: true }).last().click();
    await expect(drawer).toBeHidden();
    await expect(meera.getByRole("button", { name: "Upload a new version" })).toBeFocused();

    await openLibrary(meera);
    await expect(tileOf(meera, TITLE).getByTestId("scheduled-badge")).toBeVisible();
    await expect(tileOf(meera, TITLE).getByTestId("policy-in-force")).toContainText("v1");
  } finally {
    await Promise.all([meeraContext.close(), priyaContext.close(), arjunContext.close()]);
  }
});
