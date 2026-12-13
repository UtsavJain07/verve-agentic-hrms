import { expect, test, type Locator, type Page } from "@playwright/test";

import { chooseDemoPerson, expectAccessibleInBothThemes } from "./support";

/*
 * Recruiting: the jobs list and a job's pipeline, with reversible steps
 * only, so every run starts from the seed as it was.
 *
 * Meera (HR) opens the jobs list, then the pipeline of an open job. Meera
 * moves a candidate from Applied to Screening with the keyboard, then to
 * Interview by dragging the card; a drop on Hired is refused, and the page
 * says why. Then the candidate is moved behind the page's back, so Meera's
 * next move carries a stale version: the card goes back, the page says
 * someone changed the candidate, and the board shows the latest. The
 * candidate ends where they started; if a step fails halfway, the API puts
 * them back.
 * Both pages are audited in both themes.
 */

// Wide enough for all five columns side by side, so every column can take a drop.
test.use({ viewport: { width: 1600, height: 900 } });

/* The API, through the web app's proxy, as the page's signed-in person. */

async function apiGet<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`/api/proxy${path}`);
  expect(response.ok(), `GET ${path} answered ${response.status()}`).toBe(true);
  return (await response.json()) as T;
}

/** Changes carry the CSRF header and the page's origin, as the app's own requests do. */
async function apiPost(page: Page, path: string, data: unknown, headers: Record<string, string> = {}) {
  const response = await page.request.fetch(`/api/proxy${path}`, {
    method: "POST",
    data,
    headers: { "x-verve-csrf": "1", origin: new URL(page.url()).origin, ...headers },
  });
  expect(response.ok(), `POST ${path} answered ${response.status()}`).toBe(true);
}

interface AllowedMove {
  stage: string;
  via: string;
}

interface Card {
  id: string;
  candidate_name: string;
  stage: string;
  allowed_moves: AllowedMove[];
}

interface Pipeline {
  columns: { stage: string; applications: Card[] }[];
}

interface Application {
  id: string;
  stage: string;
  version: number;
}

/** An open job with a candidate in Applied whom the signed-in person may move on, from the seed. */
async function movableCandidate(page: Page): Promise<{ jobId: string; card: Card }> {
  const jobs = await apiGet<{ items: { id: string }[] }>(page, "/recruiting/requisitions?status=open&limit=100");
  for (const job of jobs.items) {
    const pipeline = await apiGet<Pipeline>(page, `/recruiting/requisitions/${job.id}/pipeline`);
    const applied = pipeline.columns.find((column) => column.stage === "applied")?.applications ?? [];
    const card = applied.find((candidate) => candidate.allowed_moves.some((move) => move.stage === "screening"));
    if (card) {
      return { jobId: job.id, card };
    }
  }
  throw new Error("The seed has no open job with a candidate in Applied whom Meera may move on.");
}

async function applicationOf(page: Page, id: string): Promise<Application> {
  return apiGet<Application>(page, `/recruiting/applications/${id}`);
}

/** Moves the application back towards Applied, one stage at a time, as the API allows. */
async function putBack(page: Page, id: string) {
  const backwards: Record<string, string> = { interview: "screening", screening: "applied" };
  for (let step = 0; step < 3; step += 1) {
    const now = await applicationOf(page, id);
    const to = backwards[now.stage];
    if (to === undefined) {
      return;
    }
    await apiPost(page, `/recruiting/applications/${id}/move`, { to_stage: to }, { "If-Match": `"${now.version}"` });
  }
}

const isMove = (response: { url(): string; request(): { method(): string } }) =>
  /\/api\/proxy\/recruiting\/applications\/[^/]+\/move$/.test(response.url()) && response.request().method() === "POST";

type Box = { x: number; y: number; width: number; height: number };

/**
 * Where `element` is once it has stopped moving: after a move the board's
 * cards glide to their new places, so a box read mid-glide would put the
 * pointer on whichever card is passing. The box is read until two reads,
 * a little apart, agree.
 */
async function settledBox(page: Page, element: Locator, what: string): Promise<Box> {
  await element.scrollIntoViewIfNeeded();
  let previous = await element.boundingBox();
  for (let read = 0; read < 60; read += 1) {
    await page.waitForTimeout(50);
    const next = await element.boundingBox();
    if (previous && next && previous.x === next.x && previous.y === next.y && previous.width === next.width && previous.height === next.height) {
      return next;
    }
    previous = next;
  }
  throw new Error(`${what} kept moving, or is not on screen.`);
}

/** Drags `card` onto `column` the way a person does: press, travel in steps, let go over the column's middle. */
async function dragCard(page: Page, card: Locator, column: Locator) {
  const from = await settledBox(page, card, "The card");
  const to = await settledBox(page, column, "The column");
  const start = { x: from.x + from.width / 2, y: from.y + from.height / 2 };
  // The pointer goes down on this card and no other.
  const under = await page.evaluate(({ x, y }) => document.elementFromPoint(x, y)?.closest("[data-application-id]")?.getAttribute("data-application-id") ?? null, start);
  expect(under, "the pointer is over the card being dragged").toBe(await card.getAttribute("data-application-id"));
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(start.x + 12, start.y + 12, { steps: 4 });
  await page.mouse.move(to.x + to.width / 2, to.y + Math.min(to.height / 2, 160), { steps: 16 });
  await page.mouse.up();
}

test("Meera moves a candidate by keyboard and by drag, is refused Hired, and sees a stale move put back", async ({ page }) => {
  await chooseDemoPerson(page, "meera");

  await page.goto("/app/recruiting");
  await expect(page.getByRole("heading", { level: 1, name: "Recruiting" })).toBeVisible();
  await expect(page.getByTestId("job-card").first()).toBeVisible();
  await expectAccessibleInBothThemes(page);

  const { jobId, card: seeded } = await movableCandidate(page);
  const name = seeded.candidate_name;
  await page.goto(`/app/recruiting/jobs/${jobId}`);
  const board = page.getByTestId("pipeline-board");
  await expect(board).toBeVisible();
  const card = board.locator(`[data-application-id="${seeded.id}"]`);
  await expect(card).toHaveAttribute("data-stage", "applied");
  await expectAccessibleInBothThemes(page);

  const column = (stage: string) => board.locator(`[data-testid="pipeline-column"][data-stage="${stage}"]`);
  const announcement = page.getByTestId("pipeline-announcement");

  try {
    // Applied → Screening with the keyboard: the card's Move button, then the stage.
    await card.getByRole("button", { name: `Move ${name}` }).focus();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog", { name: `Move ${name}` });
    await expect(dialog).toBeVisible();
    let moved = page.waitForResponse(isMove);
    await dialog.getByRole("button", { name: "Screening", exact: true }).press("Enter");
    expect((await moved).ok()).toBe(true);
    await expect(dialog).toHaveCount(0);
    await expect(announcement).toHaveText(`Moved ${name} to Screening.`);
    await expect(card).toHaveAttribute("data-stage", "screening");
    await expect(card.getByRole("button", { name, exact: true })).toBeFocused();

    // Screening → Interview by dragging the card onto the column. With motion reduced the cards land
    // without gliding (dragging works the same), and the drag waits for the card to be still anyway.
    await page.emulateMedia({ reducedMotion: "reduce" });
    await expect(card.getByRole("button", { name: `Move ${name}` })).toBeVisible();
    moved = page.waitForResponse(isMove);
    await dragCard(page, card, column("interview"));
    expect((await moved).ok()).toBe(true);
    await expect(announcement).toHaveText(`Moved ${name} to Interview.`);
    await expect(card).toHaveAttribute("data-stage", "interview");

    // A drop on Hired is refused: the card springs back and the page says why.
    await expect(card.getByRole("button", { name: `Move ${name}` })).toBeVisible();
    await dragCard(page, card, column("hired"));
    await expect(announcement).toHaveText(`${name} stays in Interview. Hire from an accepted offer.`);
    await expect(card).toHaveAttribute("data-stage", "interview");

    // Someone else moves the candidate meanwhile; the page does not know, so its next move is stale.
    const now = await applicationOf(page, seeded.id);
    await apiPost(page, `/recruiting/applications/${seeded.id}/move`, { to_stage: "screening" }, { "If-Match": `"${now.version}"` });
    await card.getByRole("button", { name: `Move ${name}` }).click();
    const stale = page.waitForResponse(isMove);
    await page.getByRole("dialog", { name: `Move ${name}` }).getByRole("button", { name: "Screening", exact: true }).click();
    expect((await stale).status()).toBe(412);
    await expect(page.getByText("Someone changed this candidate a moment ago. The board now shows the latest.")).toBeVisible();
    // The board is read again: the candidate is where the other move put them.
    await expect(card).toHaveAttribute("data-stage", "screening");
    await expect(card).not.toHaveAttribute("aria-busy", "true");
  } finally {
    await putBack(page, seeded.id);
  }
  expect((await applicationOf(page, seeded.id)).stage).toBe("applied");
});
