import { expect, test, type Page } from "@playwright/test";

import { chooseDemoPerson, expectAccessibleInBothThemes } from "./support";

/*
 * Talent: goals, reviews, the 9-box and announcements, with reversible steps
 * only, so every run starts from the seed as it was.
 *
 * Priya checks in on a key result and puts the value back, then reacts to a
 * post and takes the reaction back. Arjun moves a report on the 9-box with
 * the keyboard and moves them back. Meera writes a draft post and deletes
 * it, then opens the reviews page with the cycle admin. Each page is audited
 * in both themes. If a step fails halfway, the API puts things back before
 * the test ends.
 */

/* The API, through the web app's proxy, as the page's signed-in person. */

async function apiGet<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`/api/proxy${path}`);
  expect(response.ok(), `GET ${path} answered ${response.status()}`).toBe(true);
  return (await response.json()) as T;
}

/** Changes carry the CSRF header and the page's origin, as the app's own requests do. */
async function apiSend(page: Page, method: "PUT" | "PATCH" | "DELETE", path: string, data?: unknown, headers: Record<string, string> = {}) {
  const response = await page.request.fetch(`/api/proxy${path}`, {
    method,
    data,
    headers: { "x-verve-csrf": "1", origin: new URL(page.url()).origin, ...headers },
  });
  expect(response.ok(), `${method} ${path} answered ${response.status()}`).toBe(true);
}

interface KeyResult {
  id: string;
  current_value: string;
  version: number;
}

interface Goal {
  id: string;
  key_results: KeyResult[];
}

/** A key result of Priya's as the API has it now. */
async function keyResult(page: Page, id: string): Promise<KeyResult> {
  const goals = await apiGet<{ items: Goal[] }>(page, "/performance/goals?scope=mine&limit=100");
  const found = goals.items.flatMap((goal) => goal.key_results).find((candidate) => candidate.id === id);
  expect(found, `key result ${id} is among Priya's goals`).toBeDefined();
  return found as KeyResult;
}

const isCheckIn = (method: string) => (response: { url(): string; request(): { method(): string } }) =>
  response.url().includes("/api/proxy/performance/key-results/") && response.request().method() === method;

test("Priya checks in on a key result and puts it back", async ({ page }) => {
  // Two pages, each audited in both themes, and two check-ins: on a busy machine that can pass the default 30 seconds.
  test.setTimeout(60_000);
  await chooseDemoPerson(page, "priya");
  await page.goto("/app/performance");

  // The first key result Priya may check in on. From then on its row is found by its id: while the
  // check-in form is open, the row has no "Check in" button to be found by.
  const first = page.getByTestId("goal-card").getByTestId("key-result").filter({ has: page.getByRole("button", { name: /^Check in on / }) }).first();
  await expect(first).toBeVisible();
  const id = (await first.getAttribute("data-key-result-id")) ?? "";
  const title = ((await first.getByRole("button", { name: /^Check in on / }).getAttribute("aria-label")) ?? "").replace(/^Check in on /, "");
  const row = page.locator(`[data-testid="key-result"][data-key-result-id="${id}"]`);
  const before = await keyResult(page, id);

  try {
    await expectAccessibleInBothThemes(page);

    // Check in one higher than it stands, as the API has it.
    const next = String(Number(before.current_value) + 1);
    await row.getByRole("button", { name: `Check in on ${title}` }).click();
    await row.getByLabel(`Where “${title}” stands now`).fill(next);
    const saved = page.waitForResponse(isCheckIn("PATCH"));
    await row.getByRole("button", { name: "Save" }).click();
    expect((await saved).ok()).toBe(true);
    await expect(row.getByRole("button", { name: `Check in on ${title}` })).toBeFocused();
    expect(Number((await keyResult(page, id)).current_value)).toBe(Number(next));

    // And back to where it was.
    await row.getByRole("button", { name: `Check in on ${title}` }).click();
    await row.getByLabel(`Where “${title}” stands now`).fill(String(Number(before.current_value)));
    const restored = page.waitForResponse(isCheckIn("PATCH"));
    await row.getByRole("button", { name: "Save" }).click();
    expect((await restored).ok()).toBe(true);
    await expect(row.getByRole("button", { name: `Check in on ${title}` })).toBeFocused();
  } finally {
    const after = await keyResult(page, id);
    if (Number(after.current_value) !== Number(before.current_value)) {
      await apiSend(page, "PATCH", `/performance/key-results/${id}`, { current_value: before.current_value }, { "If-Match": `"${after.version}"` });
    }
  }
  expect(Number((await keyResult(page, id)).current_value)).toBe(Number(before.current_value));

  // The reviews page, with Priya's own review, passes the audit too.
  await page.goto("/app/performance/reviews");
  await expect(page.getByTestId("my-review")).toBeVisible();
  await expectAccessibleInBothThemes(page);
});

interface Reaction {
  kind: string;
  count: number;
  mine: boolean;
}

/** The viewer's reaction of `kind` to a post, as the API has it now. */
async function reactionOf(page: Page, postId: string, kind: string): Promise<Reaction> {
  const post = await apiGet<{ reactions: Reaction[] }>(page, `/announcements/${postId}`);
  return post.reactions.find((reaction) => reaction.kind === kind) ?? { kind, count: 0, mine: false };
}

const isReaction = (response: { url(): string; request(): { method(): string } }) =>
  /\/api\/proxy\/announcements\/[^/]+\/reactions\//.test(response.url()) && ["PUT", "DELETE"].includes(response.request().method());

test("Priya reacts to a post and takes the reaction back", async ({ page }) => {
  await chooseDemoPerson(page, "priya");
  await page.goto("/app/announcements");

  const feed = page.getByTestId("announcement-feed");
  await expect(feed).toBeVisible();
  await expectAccessibleInBothThemes(page);

  const bar = feed.getByTestId("reaction-bar").first();
  const celebrate = bar.locator('[data-reaction="party"]');
  const post = (await feed.locator("[data-post-id]").first().getAttribute("data-post-id")) ?? "";
  const before = await reactionOf(page, post, "party");

  try {
    await expect(celebrate).toHaveAttribute("aria-pressed", String(before.mine));
    const name = await celebrate.textContent();

    const first = page.waitForResponse(isReaction);
    await celebrate.click();
    await expect(celebrate).toHaveAttribute("aria-pressed", String(!before.mine));
    expect((await first).ok()).toBe(true);

    const second = page.waitForResponse(isReaction);
    await celebrate.click();
    await expect(celebrate).toHaveAttribute("aria-pressed", String(before.mine));
    expect((await second).ok()).toBe(true);
    await expect(celebrate).toHaveText(name ?? "");
  } finally {
    const after = await reactionOf(page, post, "party");
    if (after.mine !== before.mine) {
      await apiSend(page, before.mine ? "PUT" : "DELETE", `/announcements/${post}/reactions/party`);
    }
  }
  expect((await reactionOf(page, post, "party")).mine).toBe(before.mine);
});

interface Placement {
  employee: { id: string };
  performance: number;
  potential: number;
  version: number;
}

interface Cycle {
  id: string;
  status: string;
  year: number;
  kind: string;
}

/** The cycle the 9-box opens on: the newest closed one, else the active one. */
async function calibrationCycle(page: Page): Promise<Cycle> {
  const cycles = await apiGet<Cycle[]>(page, "/performance/cycles");
  const newestFirst = [...cycles].sort((a, b) => b.year - a.year || b.kind.localeCompare(a.kind));
  const cycle = newestFirst.find((candidate) => candidate.status === "closed") ?? newestFirst.find((candidate) => candidate.status === "active");
  expect(cycle, "a cycle to calibrate").toBeDefined();
  return cycle as Cycle;
}

async function placementOf(page: Page, cycleId: string, personId: string): Promise<Placement> {
  const board = await apiGet<{ placements: Placement[] }>(page, `/performance/ninebox?cycle=${cycleId}`);
  const placement = board.placements.find((candidate) => candidate.employee.id === personId);
  expect(placement, `${personId} is placed`).toBeDefined();
  return placement as Placement;
}

const isPlacement = (response: { url(): string; request(): { method(): string } }) =>
  response.url().includes("/api/proxy/performance/ninebox/") && response.request().method() === "PUT";

test("Arjun moves a report on the 9-box with the keyboard, and back", async ({ page }) => {
  await chooseDemoPerson(page, "arjun");
  await page.goto("/app/performance/ninebox");

  const board = page.getByTestId("ninebox");
  await expect(board).toBeVisible();
  await expectAccessibleInBothThemes(page);

  // Someone Arjun may move: a tile that is a button, in one of the nine cells.
  const tile = board.getByTestId("ninebox-cell").getByRole("button").first();
  const personId = (await tile.getAttribute("data-person-id")) ?? "";
  const cycle = await calibrationCycle(page);
  const before = await placementOf(page, cycle.id, personId);
  const person = board.locator(`button[data-person-id="${personId}"]`);

  try {
    await person.focus();
    await page.keyboard.press("Enter");
    let dialog = page.getByRole("dialog", { name: /^Move / });
    await expect(dialog).toBeVisible();
    // Their name as the dialog says it ("Move Priya Nair"), which is also what the live region uses.
    const name = ((await dialog.getByRole("heading").first().textContent()) ?? "").replace(/^Move /, "").trim();
    // The cell they are in is marked and cannot be chosen; any other can.
    const home = (await dialog.locator('button[aria-current="true"]').getAttribute("aria-label")) ?? "";
    const away = dialog.getByRole("button", { name: /: / }).and(page.locator("button:not([disabled])")).first();
    const awayName = ((await away.getAttribute("aria-label")) ?? "").split(": ")[1] ?? "";

    const moved = page.waitForResponse(isPlacement);
    await away.press("Enter");
    expect((await moved).ok()).toBe(true);
    await expect(dialog).toHaveCount(0);
    await expect(page.getByTestId("ninebox-announcement")).toHaveText(`Moved ${name} to ${awayName}.`);
    await expect(person).toBeFocused();

    // And back where they were.
    await page.keyboard.press("Enter");
    dialog = page.getByRole("dialog", { name: `Move ${name}` });
    const back = page.waitForResponse(isPlacement);
    await dialog.getByRole("button", { name: home }).press("Enter");
    expect((await back).ok()).toBe(true);
    await expect(page.getByTestId("ninebox-announcement")).toHaveText(`Moved ${name} to ${home.split(": ")[1] ?? ""}.`);
  } finally {
    const after = await placementOf(page, cycle.id, personId);
    if (after.performance !== before.performance || after.potential !== before.potential) {
      await apiSend(
        page,
        "PUT",
        `/performance/ninebox/${cycle.id}/${personId}`,
        { performance: before.performance, potential: before.potential },
        { "If-Match": `"${after.version}"` },
      );
    }
  }
  const after = await placementOf(page, cycle.id, personId);
  expect([after.performance, after.potential]).toEqual([before.performance, before.potential]);
});

test("Meera writes a draft post and deletes it", async ({ page }) => {
  await chooseDemoPerson(page, "meera");
  await page.goto("/app/announcements");
  const title = `Draft to delete ${Date.now()}`;

  try {
    await page.getByRole("button", { name: "New post" }).click();
    const drawer = page.getByRole("dialog", { name: "New post" });
    await expect(drawer).toBeVisible();
    await drawer.getByLabel("Title", { exact: true }).fill(title);
    await drawer.getByLabel("Text", { exact: true }).fill("A short draft that is deleted straight after it is saved.");
    await drawer.getByText("Save as draft", { exact: true }).click();
    await drawer.getByRole("button", { name: "Save draft" }).click();
    await expect(drawer).toHaveCount(0);

    await page.getByRole("navigation", { name: "Announcement views" }).getByRole("link", { name: "Drafts" }).click();
    await expect(page).toHaveURL(/view=drafts/);
    const row = page.getByTestId("post-row").filter({ hasText: title });
    await expect(row).toBeVisible();
    await expectAccessibleInBothThemes(page);

    await row.getByRole("button", { name: `Delete “${title}”` }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: "Delete draft" }).click();
    await expect(row).toHaveCount(0);
  } finally {
    // Whatever happened above, no draft of this run is left behind. The clean-up gets 15 seconds
    // of its own, so a slow page above never leaves it without time.
    test.info().setTimeout(test.info().timeout + 15_000);
    const drafts = await apiGet<{ items: { id: string; title: string }[] }>(page, "/announcements?status=draft&limit=50");
    for (const draft of drafts.items.filter((candidate) => candidate.title === title)) {
      await apiSend(page, "DELETE", `/announcements/${draft.id}`);
    }
  }
});

// A test of its own, so a slow audit here never eats the draft test's time and its clean-up.
test("Meera's reviews page, with the cycle admin, passes the audit", async ({ page }) => {
  await chooseDemoPerson(page, "meera");
  await page.goto("/app/performance/reviews");
  await expect(page.getByTestId("cycle-admin")).toBeVisible();
  await expectAccessibleInBothThemes(page);
});
