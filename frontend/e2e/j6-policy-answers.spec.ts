import { expect, test, type Browser, type Locator, type Page } from "@playwright/test";

import { chooseDemoPerson, expectAccessible, expectAccessibleInBothThemes, type Persona } from "./support";

/*
 * Journey 6: answers from the policies, cited, and only from what each
 * person may read.
 *
 * Meera (HR) uploads a new Volunteering leave policy, a Markdown file built
 * here, watches it pass through the pipeline to Ready and publishes it.
 * Priya asks whether unused sick leave carries forward: the answer arrives
 * with numbered citations, resting the pointer on the leave policy's chip
 * shows that policy's version and the passage it rests on, and "Open at
 * passage" opens the policy at the cited passage. On a fresh page Priya
 * asks what the manager handbook says about calibration huddles and gets
 * the abstention, with no chip and no source, and Priya's library has no
 * manager handbook. Arjun, a manager, asks the same question (with motion
 * reduced) and gets an answer cited from the Manager handbook. Kabir opens
 * the AI usage card: it lists today's calls per model and, on a replay
 * stack, the replayed ones.
 *
 * The journey checks structure, never the answers' wording, so it passes on
 * recordings of the demo models and of live ones alike. Each question is
 * the first on its page, so no earlier turn is sent with it and the
 * recorded requests match on every run. The uploaded policy cannot be
 * uploaded twice, so the journey needs a fresh stack and stops at once,
 * saying so, when the policy is already there. Every page visited is
 * audited with axe, the knowledge pages in both themes.
 */

const POLICY_TITLE = "Volunteering leave policy";
const POLICY_FILE = "volunteering-leave-policy.md";

/** The policy Meera uploads. Its text never changes: the recordings the journey replays include its passages. */
const POLICY_MARKDOWN = [
  "# Volunteering leave policy",
  "",
  "SYNTHETIC POLICY. Azulejo Labs is a fictional company; this document is for demonstration only.",
  "",
  "## Purpose",
  "",
  "Azulejo Labs gives every employee paid time to volunteer with a registered charity or a community group.",
  "Volunteering leave is separate from earned leave, sick leave and casual leave, and it does not reduce them.",
  "",
  "## Who can take it",
  "",
  "Every employee who has completed their probation can take volunteering leave.",
  "An employee on a notice period can take it only with their manager's approval.",
  "",
  "## How much leave there is",
  "",
  "Each employee has 2 days of volunteering leave in each leave year, from 1 April to 31 March.",
  "The days can be taken as whole days or as half days.",
  "Unused volunteering leave does not carry forward to the next leave year and is not paid out.",
  "",
  "## How to apply",
  "",
  "The employee applies in Verve at least 5 working days before the volunteering day and names the organisation.",
  "Their manager approves or declines the request within 2 working days.",
  "After the day, the employee uploads a short confirmation from the organisation, such as an email to volunteering@example.com.",
  "",
  "## What does not count",
  "",
  "Work for a political party, a religious ceremony or a family member's business is not volunteering leave.",
  "Fundraising for a cause the employee chooses is welcome, but it is done in the employee's own time.",
  "",
  "## Questions",
  "",
  "Questions about this policy go to the HR team at hr@example.com.",
  "",
].join("\n");

const SICK_LEAVE_QUESTION = "Can I carry forward unused sick leave?";
const HUDDLES_QUESTION = "What does the manager handbook say about calibration huddles?";

/** A page signed in as `persona` in a context of its own, motion reduced when asked. */
async function signedIn(browser: Browser, persona: Persona, options: { reducedMotion?: "reduce" } = {}): Promise<Page> {
  const context = await browser.newContext(options.reducedMotion ? { reducedMotion: options.reducedMotion } : {});
  const page = await context.newPage();
  await chooseDemoPerson(page, persona);
  return page;
}

/**
 * Opens Ask policies afresh, asks `question` with the keyboard and waits for
 * the answer to finish. Returns the question's turn.
 */
async function ask(page: Page, question: string): Promise<Locator> {
  await page.goto("/app/knowledge/ask");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  const box = page.getByTestId("ask-composer").getByRole("textbox");
  await expect(box).toBeEditable();
  await box.fill(question);
  await box.press("Enter");
  const turn = page.getByTestId("ask-turn").first();
  await expect(turn.getByRole("heading", { name: question })).toBeVisible();
  // One finished answer: the region is no longer busy, and the one announcement has been made.
  await expect(turn).toHaveAttribute("data-status", "completed", { timeout: 60_000 });
  await expect(turn.getByTestId("ask-answer")).toHaveAttribute("aria-busy", "false");
  await expect(page.getByTestId("ask-announcement")).not.toBeEmpty();
  return turn;
}

/** The library's policy tiles, once they have loaded (the leave policy is there for everyone). */
async function openLibrary(page: Page): Promise<Locator> {
  await page.goto("/app/knowledge");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  const tiles = page.getByTestId("policy-tile");
  await expect(tiles.getByRole("heading", { level: 2, name: "Leave policy", exact: true })).toBeVisible();
  return tiles;
}

/** Fails at once, saying what to do, when an earlier run already uploaded the policy. */
async function expectFreshStack(page: Page) {
  const response = await page.request.get(`/api/proxy/knowledge/documents?q=${encodeURIComponent("Volunteering")}&include=drafts`);
  expect(response.ok(), "the policy list answers").toBe(true);
  const { items } = (await response.json()) as { items: { title: string }[] };
  expect(
    items.filter((item) => item.title === POLICY_TITLE).map((item) => item.title),
    "The Volunteering leave policy is already uploaded: J6 needs a fresh stack. Reset the stack and run it again.",
  ).toEqual([]);
}

test("Meera publishes a policy, Priya gets cited answers and an honest abstention, Arjun gets the manager's answer, and Kabir sees the calls", async ({ browser }) => {
  test.setTimeout(360_000);

  // 1. Meera uploads the Volunteering leave policy, watches it reach Ready and publishes it.
  const meera = await signedIn(browser, "meera");
  await expectFreshStack(meera);
  await openLibrary(meera);
  await expectAccessibleInBothThemes(meera);
  await meera.getByRole("button", { name: "Upload policy", exact: true }).click();
  const drawer = meera.getByRole("dialog");
  await expect(drawer).toBeVisible();
  // The audience stays at everyone and the date at today: only the file, its title and its category are chosen.
  await drawer.getByLabel("File", { exact: true }).setInputFiles({ name: POLICY_FILE, mimeType: "text/markdown", buffer: Buffer.from(POLICY_MARKDOWN, "utf8") });
  await drawer.getByLabel("Title", { exact: true }).fill(POLICY_TITLE);
  await drawer.getByLabel("Category", { exact: true }).selectOption("leave");
  await expectAccessibleInBothThemes(meera);
  await drawer.getByRole("button", { name: "Upload", exact: true }).click();
  // The drawer becomes the pipeline; once the policy is indexed it offers to publish it, with no second question.
  const publish = drawer.getByRole("button", { name: "Publish", exact: true });
  await expect(publish).toBeEnabled({ timeout: 120_000 });
  await expectAccessibleInBothThemes(meera);
  await publish.click();
  await expect(publish).toBeHidden({ timeout: 30_000 });
  await expect(drawer.getByTestId("published-note")).toBeVisible();
  await meera.context().close();

  // 2. Priya asks about sick leave: a cited answer, the leave policy's passage on its chip, and the passage opened.
  const priya = await signedIn(browser, "priya");
  const sickLeave = await ask(priya, SICK_LEAVE_QUESTION);
  await expect(sickLeave).not.toHaveAttribute("data-abstained", "true");
  await expect(sickLeave.getByTestId("ask-sentence").first()).toBeVisible();
  const chips = sickLeave.getByTestId("citation-chip");
  expect(await chips.count()).toBeGreaterThan(0);
  await expect(sickLeave.getByTestId("ask-source").first()).toBeVisible();
  await expectAccessibleInBothThemes(priya);

  const leaveChip = sickLeave.getByRole("button", { name: /^Source \d+: Leave policy, version 2$/ }).first();
  await expect(leaveChip).toBeVisible();
  await leaveChip.hover();
  const popover = priya.getByTestId("citation-popover");
  await expect(popover).toBeVisible();
  await expect(popover.getByText("Leave policy", { exact: true })).toBeVisible();
  await expect(popover.getByText(/^v2 · /)).toBeVisible();
  await expect(popover.getByTestId("citation-quote")).not.toBeEmpty();
  await popover.getByRole("link").click();
  await priya.waitForURL(/\/app\/knowledge\/[0-9a-f-]{36}\?version=[0-9a-f-]{36}&chunk=[0-9a-f-]{36}/);
  // The viewer marks the cited passage, scrolls it into view and moves focus to it.
  const cited = priya.getByRole("region", { name: "Cited passage", exact: true });
  await expect(cited).toBeVisible({ timeout: 30_000 });
  await expect(cited).toBeFocused();
  await expect(cited).toBeInViewport();
  await expectAccessibleInBothThemes(priya);

  // 3. On a fresh page, Priya asks about calibration huddles: the abstention, no chip, no source.
  const huddlesForPriya = await ask(priya, HUDDLES_QUESTION);
  await expect(huddlesForPriya).toHaveAttribute("data-abstained", "true");
  await expect(huddlesForPriya.getByTestId("ask-abstention")).toBeVisible();
  await expect(huddlesForPriya.getByTestId("citation-chip")).toHaveCount(0);
  await expect(huddlesForPriya.getByTestId("ask-source")).toHaveCount(0);
  await expectAccessibleInBothThemes(priya);
  // Nothing in Priya's library gives the handbook away either.
  const priyasLibrary = await openLibrary(priya);
  await expect(priyasLibrary.getByRole("heading", { level: 2, name: "Manager handbook", exact: true })).toHaveCount(0);
  await expect(priya.getByText("Manager handbook")).toHaveCount(0);
  await priya.context().close();

  // 4. Arjun, a manager, asks the same question with motion reduced: an answer cited from the Manager handbook.
  const arjun = await signedIn(browser, "arjun", { reducedMotion: "reduce" });
  const huddlesForArjun = await ask(arjun, HUDDLES_QUESTION);
  await expect(huddlesForArjun).not.toHaveAttribute("data-abstained", "true");
  await expect(huddlesForArjun.getByTestId("ask-sentence").first()).toBeVisible();
  expect(await huddlesForArjun.getByTestId("citation-chip").count()).toBeGreaterThan(0);
  await expect(huddlesForArjun.getByTestId("ask-source").filter({ hasText: "Manager handbook" }).first()).toBeVisible();
  await expectAccessibleInBothThemes(arjun);
  await arjun.context().close();

  // 5. Kabir opens AI usage: today's calls per model, and on a replay stack the replayed ones.
  const kabir = await signedIn(browser, "kabir");
  await kabir.goto("/app/admin/ai-usage");
  await expect(kabir.getByRole("heading", { level: 1 })).toBeVisible();
  const overview = kabir.getByTestId("ai-usage-overview");
  await expect(overview).toBeVisible({ timeout: 30_000 });
  const models = kabir.getByTestId("ai-usage-model");
  expect(await models.count()).toBeGreaterThan(0);
  const counts = await models.evaluateAll((rows) =>
    rows.map((row) => ({ requests: Number(row.getAttribute("data-requests")), replayed: Number(row.getAttribute("data-replayed")) })),
  );
  expect(counts.reduce((sum, row) => sum + row.requests + row.replayed, 0), "today's calls are counted").toBeGreaterThan(0);
  if ((await overview.getAttribute("data-mode")) === "replay") {
    expect(counts.some((row) => row.replayed > 0), "replayed calls are counted apart").toBe(true);
    await expect(kabir.locator('[data-testid="ai-usage-replayed"]:not([data-count="0"])').first()).toBeVisible();
  }
  await expectAccessible(kabir);
  await kabir.context().close();
});
