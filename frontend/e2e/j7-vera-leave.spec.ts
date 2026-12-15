import { expect, test, type Locator, type Page } from "@playwright/test";

import { chooseDemoPerson, expectAccessibleInBothThemes, openVera } from "./support";

/*
 * Journey 7: Vera prepares a leave request, Priya approves it, and the run
 * can be inspected afterwards.
 *
 * Priya, on the leave page, opens Vera with the keyboard and asks for casual
 * leave next Thursday and Friday. The drawer streams the turn and Vera's
 * proposal arrives as a card: the leave type, the two dates, two days, the
 * balance before and after, and its risk. Priya reloads while it waits and
 * the card comes back from the run. Priya approves: the stamp lands and the
 * done line names the new request and the manager it now waits for. Arjun,
 * in a browser of their own, finds the request in the approvals inbox with
 * its impact brief. Priya then opens the Run Inspector: every step the run
 * took is done, the timeline is drawn, the router's step shows its prompt,
 * version and model, and the replay plays to the end.
 *
 * Every value checked is read from the API or the page: today's date, the
 * casual leave type, the balance, Priya's manager, the new request's code
 * and the run's own steps. The journey runs on the frozen replay stack,
 * whose recordings include Vera's model calls for this question. At the end
 * the request is cancelled, so every run starts from the same place.
 */

const QUESTION = "apply casual leave next Thu–Fri";

/** The steps a plan fans out to, once per task. */
const TASK_NODES = new Set(["specialist", "knowledge"]);

interface LeaveType {
  id: string;
  code: string;
  name: string;
  active: boolean;
}

interface Balance {
  code: string;
  balance: string;
  available: string;
}

interface OwnRequest {
  id: string;
  code: string;
  start_date: string;
  end_date: string;
  status: string;
}

interface RunStep {
  node: string;
  task_id?: string | null;
  ended_seq?: number | null;
  calls?: { prompt_id: string | null; prompt_version: number | null; model: string }[];
}

/* Dates, in UTC like the app's own calendar code. */

const DAY_MS = 86_400_000;
const DAY_MONTH = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
const SHORT_DAY = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });

const at = (date: string) => Date.parse(`${date}T00:00:00Z`);
const addDays = (date: string, days: number) => new Date(at(date) + days * DAY_MS).toISOString().slice(0, 10);
/** "29 Oct", the part of a date every way of writing it shares. */
const dayMonth = (date: string) => DAY_MONTH.format(at(date));
/** "Thu 29 Oct", as the inbox names dates. */
const shortDay = (date: string) => SHORT_DAY.format(at(date)).replace(",", "");

/** The first Thursday after `today`, and the Friday after it: "next Thu–Fri". */
function nextThursdayAndFriday(today: string): [string, string] {
  let thursday = addDays(today, 1);
  while (new Date(at(thursday)).getUTCDay() !== 4) {
    thursday = addDays(thursday, 1);
  }
  return [thursday, addDays(thursday, 1)];
}

/* The API, through the web app's proxy, as the page's signed-in person. */

async function apiGet<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`/api/proxy${path}`);
  expect(response.ok(), `GET ${path} answered ${response.status()}`).toBe(true);
  return (await response.json()) as T;
}

async function apiPost(page: Page, path: string) {
  const response = await page.request.post(`/api/proxy${path}`, { headers: { "x-verve-csrf": "1", origin: new URL(page.url()).origin } });
  expect(response.ok(), `POST ${path} answered ${response.status()}`).toBe(true);
}

/** Priya's request for exactly these two days that is still open, if there is one. */
async function openRequestFor(page: Page, first: string, second: string): Promise<OwnRequest | undefined> {
  const { items } = await apiGet<{ items: OwnRequest[] }>(page, "/leave/requests?mine=true&limit=50");
  return items.find((request) => request.start_date === first && request.end_date === second && (request.status === "pending" || request.status === "approved"));
}

/** The value a preview row shows for the label matching `label`: "8 → 6" reads as its before and after. */
function previewValue(card: Locator, label: RegExp): Locator {
  return card.locator("dt", { hasText: label }).first().locator("xpath=following-sibling::dd[1]");
}

test("Priya has Vera prepare casual leave, approves the card, Arjun sees the request, and the run can be inspected", async ({ browser }) => {
  test.setTimeout(300_000);
  const priyaContext = await browser.newContext();
  const priya = await priyaContext.newPage();
  let first = "";
  let second = "";

  try {
    // 1. Priya signs in and opens the leave page; what the card should say comes from the API.
    const priyaName = await chooseDemoPerson(priya, "priya");
    await priya.goto("/app/leave");
    await expect(priya.getByRole("heading", { level: 1, name: "Leave" })).toBeVisible();

    const { clock } = await apiGet<{ clock: { today: string } }>(priya, "/meta");
    [first, second] = nextThursdayAndFriday(clock.today);
    test.info().annotations.push({ type: "dates", description: `${first} and ${second}` });
    expect(await openRequestFor(priya, first, second), "Priya has no open request for those days yet: J7 needs them free").toBeUndefined();

    const types = await apiGet<LeaveType[]>(priya, "/leave/types");
    const casual = types.find((type) => type.code === "CL" && type.active);
    expect(casual, "an active casual leave type").toBeTruthy();
    const leaveType = casual as LeaveType;
    const balances = await apiGet<{ items: Balance[] }>(priya, "/leave/balances");
    const casualBalance = balances.items.find((balance) => balance.code === leaveType.code);
    expect(casualBalance, "Priya's casual leave balance").toBeTruthy();
    // The card may count from the balance or from what is free to take now; either way, two days come off it.
    const balanceNow = new Set([Number(casualBalance!.balance), Number(casualBalance!.available)]);

    const me = await apiGet<{ employee: { manager: { name: string } | null } | null }>(priya, "/auth/me");
    const manager = me.employee?.manager?.name;
    expect(manager, "Priya's manager").toBeTruthy();

    // 2. Priya opens Vera with the keyboard and asks; the drawer streams the turn.
    let drawer = await openVera(priya);
    await drawer.getByRole("textbox", { name: "Message Vera" }).fill(QUESTION);
    await drawer.getByRole("textbox", { name: "Message Vera" }).press("Enter");
    const turn = drawer.getByTestId("vera-turn").filter({ has: priya.getByRole("heading", { name: QUESTION }) });
    await expect(turn).toBeVisible();
    await expect(turn.getByTestId("mini-graph-slot")).toBeVisible();

    // 3. The proposal arrives as a card: leave type, dates, two days, the balance before and after, and its risk.
    let card = turn.getByTestId("approval-card");
    await expect(card).toBeVisible({ timeout: 60_000 });
    await expect(card).toHaveAccessibleName("Your approval is needed");
    await expect(turn).toHaveAttribute("data-status", "waiting_approval");
    const action = card.getByTestId("approval-action");
    await expect(action).toHaveCount(1);
    await expect(action).toHaveAttribute("data-status", "proposed");
    await expect(action).toContainText(new RegExp(leaveType.name, "i"));
    await expect(action).toContainText(dayMonth(first));
    await expect(action).toContainText(dayMonth(second));
    // The card's text runs its parts together ("2 daysCasual leave"), so the count is read from its row.
    await expect(action).toContainText("2 days");
    await expect(previewValue(action, /working days/i)).toHaveText("2");
    await expect(action.getByTestId("risk-chip")).toHaveText("Low risk");

    const balanceText = (await previewValue(action, /balance/i).innerText()).replace(/\s+/g, " ");
    const [before, after] = (balanceText.match(/\d+(?:\.\d+)?/g) ?? []).map(Number);
    expect(balanceNow.has(before!), `the balance before (${balanceText}) is Priya's balance from the API`).toBe(true);
    expect(after, `the balance after (${balanceText}) is two days less`).toBe(before! - 2);
    await expectAccessibleInBothThemes(priya);

    // 4. A reload while it waits: the drawer starts closed, the launcher says a proposal waits, and the card comes back from the run.
    await priya.reload();
    await expect(priya.getByRole("heading", { level: 1, name: "Leave" })).toBeVisible();
    await expect(priya.getByTestId("copilot-launcher")).toHaveAttribute("data-waiting", "true", { timeout: 30_000 });
    drawer = await openVera(priya);
    card = drawer.getByTestId("vera-turn").filter({ has: priya.getByRole("heading", { name: QUESTION }) }).getByTestId("approval-card");
    await expect(card).toBeVisible({ timeout: 30_000 });
    await expect(card.getByTestId("approval-action")).toHaveAttribute("data-status", "proposed");

    // 5. Priya approves: the stamp lands, and the done line names the new request and the manager it waits for.
    await card.getByRole("button", { name: "Approve", exact: true }).click();
    const stamp = card.getByTestId("stamp");
    await expect(stamp).toBeVisible();
    await expect(stamp).toHaveAttribute("data-decision", "approve");
    await expect(card.getByTestId("approval-action")).toHaveAttribute("data-status", "executed", { timeout: 60_000 });

    await expect.poll(async () => (await openRequestFor(priya, first, second))?.status, { timeout: 30_000 }).toBe("pending");
    const request = (await openRequestFor(priya, first, second)) as OwnRequest;
    const status = card.getByTestId("approval-status");
    await expect(status).toContainText(`Done: ${request.code}`);
    await expect(status).toContainText(`waiting for ${manager}’s approval`, { timeout: 30_000 });
    await expect(status.getByRole("link", { name: "Open" })).toBeVisible();
    await expectAccessibleInBothThemes(priya);

    // 6. Arjun, in a browser of their own, finds the request in the inbox with its impact brief.
    const arjunContext = await browser.newContext();
    try {
      const arjun = await arjunContext.newPage();
      await chooseDemoPerson(arjun, "arjun");
      await arjun.goto("/app/approvals");
      await expect(arjun.getByRole("heading", { level: 1, name: "Approvals" })).toBeVisible();
      const subject = `${leaveType.name}, ${shortDay(first)} to ${shortDay(second)} (2 days)`;
      const queued = arjun.getByTestId("inbox-item").filter({ hasText: priyaName }).filter({ hasText: subject });
      await expect(queued).toBeVisible({ timeout: 30_000 });
      await queued.getByRole("button").click();
      const inboxCard = arjun.getByTestId("approval-card").filter({ hasText: subject });
      await expect(inboxCard.getByTestId("approval-subject")).toHaveText(subject);
      await expect(inboxCard.getByTestId("impact-brief")).toBeVisible();
    } finally {
      await arjunContext.close();
    }

    // 7. Priya opens the Run Inspector from the turn.
    const inspect = drawer.getByTestId("vera-turn").filter({ has: priya.getByRole("heading", { name: QUESTION }) }).getByRole("link", { name: "Inspect this run" });
    const href = await inspect.getAttribute("href");
    const runId = /\/app\/vera\/runs\/([^/?#]+)$/.exec(href ?? "")?.[1];
    expect(runId, `the Inspector link (${href})`).toBeTruthy();
    await inspect.click();
    await priya.waitForURL(`**/app/vera/runs/${runId}`);
    await expect(priya.getByRole("heading", { level: 1, name: "Run Inspector" })).toBeVisible();
    const inspector = priya.getByTestId("run-inspector");
    await expect(inspector).toHaveAttribute("data-status", "completed", { timeout: 30_000 });
    await expect(inspector.getByTestId("run-outcome")).toHaveAttribute("data-outcome", "executed");

    // Every step the run took is done on the graph: the run's own steps, read from the API.
    const run = await apiGet<{ steps: RunStep[] }>(priya, `/copilot/runs/${runId}`);
    const taken = run.steps.filter((step) => step.ended_seq != null);
    expect(taken.map((step) => step.node)).toEqual(expect.arrayContaining(["route", "approval_gate", "execute", "confirm"]));
    const graphSteps = inspector.getByTestId("run-graph").getByRole("list", { name: "Steps of this run" });
    await expect(inspector.getByTestId("events-state")).toHaveAttribute("data-state", "done", { timeout: 30_000 });
    for (const step of taken) {
      // A plan's tasks are drawn as steps of their own, one per task.
      const id = step.task_id && TASK_NODES.has(step.node) ? `${step.node}:${step.task_id}` : step.node;
      await expect(graphSteps.locator(`li[data-step="${id}"]`)).toHaveAttribute("data-state", "done");
    }

    // The timeline is drawn, a bar per step at least.
    const timeline = inspector.getByTestId("timeline");
    await expect(timeline).toBeVisible();
    expect(Number(await timeline.getAttribute("data-bars"))).toBeGreaterThanOrEqual(taken.length);

    // The router's step shows its prompt, its version and the model that answered.
    const routeCall = run.steps.find((step) => step.node === "route")?.calls?.[0];
    expect(routeCall?.prompt_id, "the route step's model call").toBe("copilot.route");
    const routeStep = inspector.locator('[data-testid="step"][data-node="route"]').first();
    await routeStep.locator("summary").click();
    const modelCall = routeStep.getByTestId("model-call").first();
    await expect(modelCall).toHaveAttribute("data-prompt", "copilot.route");
    await expect(modelCall).toContainText(`copilot.route, version ${routeCall!.prompt_version}`);
    await expect(modelCall).toContainText(routeCall!.model);
    await expectAccessibleInBothThemes(priya);

    // Replay plays the run again over the graph, to its last event.
    const controls = inspector.getByTestId("replay-controls");
    const total = await controls.getByRole("slider", { name: "Replay position" }).getAttribute("max");
    await controls.getByRole("button", { name: "Replay", exact: true }).click();
    await expect(controls).toHaveAttribute("data-playing", "true");
    await expect.poll(async () => Number(await controls.getAttribute("data-position"))).toBeGreaterThan(0);
    await expect(controls).toHaveAttribute("data-position", total ?? "", { timeout: 90_000 });
    await expect(controls).toHaveAttribute("data-playing", "false");
    await expect(inspector.getByTestId("agent-graph")).toHaveAttribute("data-phase", "completed");
  } finally {
    // The request Vera made is cancelled, so the next run finds the days free and the balance as it was.
    if (first && second) {
      const left = await openRequestFor(priya, first, second);
      if (left) {
        await apiPost(priya, `/leave/requests/${left.id}/cancel`);
      }
    }
    await priyaContext.close();
  }
});
