import { expect, test, type Locator, type Page } from "@playwright/test";

import { chooseDemoPerson, expectAccessibleInBothThemes } from "./support";

/*
 * Journey 3: leave and its approval, with two people signed in at once.
 *
 * Arjun opens the approvals inbox and leaves it open. In a second browser,
 * Priya applies for the next two free working days, worked out from the API
 * (the office's calendar and holidays, Priya's own requests, and the preview's
 * verdict), never hard-coded. Arjun's inbox shows the request without a
 * reload; Arjun reads its impact brief and approves it with the stamp. Priya
 * then sees the notification arrive and the balance drop. At the end Priya
 * cancels the leave, so every run starts from the same place.
 */

interface LeaveType {
  id: string;
  code: string;
  name: string;
  active: boolean;
}

interface OwnRequest {
  id: string;
  code: string;
  start_date: string;
  end_date: string;
  status: string;
}

interface Preview {
  days: string;
  overlaps_own: unknown[];
  can_apply: boolean;
}

/* Dates, in UTC like the app's own calendar code. */

const DAY_MS = 86_400_000;
const LONG_DAY = new Intl.DateTimeFormat("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
const SHORT_DAY = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
const MONTH = new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });

const at = (date: string) => Date.parse(`${date}T00:00:00Z`);
const addDays = (date: string, days: number) => new Date(at(date) + days * DAY_MS).toISOString().slice(0, 10);
const isWeekend = (date: string) => [0, 6].includes(new Date(at(date)).getUTCDay());
/** "Friday 11 December 2026", as each day of the range picker is named. */
const longDay = (date: string) => LONG_DAY.format(at(date)).replace(",", "");
/** "Fri 11 Dec", as the inbox names dates. */
const shortDay = (date: string) => SHORT_DAY.format(at(date)).replace(",", "");

/* The API, through the web app's proxy, as the page's signed-in person. */

async function apiGet<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`/api/proxy${path}`);
  expect(response.ok(), `GET ${path} answered ${response.status()}`).toBe(true);
  return (await response.json()) as T;
}

/** Changes carry the CSRF header and the page's origin, as the app's own requests do. */
async function apiPost<T>(page: Page, path: string, data?: unknown): Promise<T> {
  const response = await page.request.post(`/api/proxy${path}`, {
    data,
    headers: { "x-verve-csrf": "1", origin: new URL(page.url()).origin },
  });
  expect(response.ok(), `POST ${path} answered ${response.status()}`).toBe(true);
  return (await response.json()) as T;
}

/**
 * The first two consecutive working days after today that Priya is free on:
 * not a weekend, not a holiday at Priya's office, not inside one of Priya's
 * requests that is waiting or approved. The API has the last word: its preview
 * must count exactly two days, clash with nothing and allow the request.
 */
async function nextTwoFreeWorkingDays(page: Page, leaveType: LeaveType): Promise<[string, string]> {
  const { clock } = await apiGet<{ clock: { today: string } }>(page, "/meta");
  const year = Number(clock.today.slice(0, 4));
  const holidays = new Set<string>();
  for (const calendarYear of [year, year + 1]) {
    for (const holiday of await apiGet<{ date: string }[]>(page, `/holidays?year=${calendarYear}`)) {
      holidays.add(holiday.date);
    }
  }
  const { items } = await apiGet<{ items: OwnRequest[] }>(page, "/leave/requests?mine=true&limit=100");
  const booked = items.filter((request) => request.status === "pending" || request.status === "approved");

  const isWorkingDay = (date: string) => !isWeekend(date) && !holidays.has(date);
  const isFree = (date: string) => isWorkingDay(date) && !booked.some((request) => request.start_date <= date && date <= request.end_date);
  const nextWorkingDay = (date: string) => {
    let next = addDays(date, 1);
    while (!isWorkingDay(next)) {
      next = addDays(next, 1);
    }
    return next;
  };

  for (let first = nextWorkingDay(clock.today), tries = 0; tries < 80; first = nextWorkingDay(first), tries += 1) {
    const second = nextWorkingDay(first);
    if (!isFree(first) || !isFree(second)) {
      continue;
    }
    const preview = await apiPost<Preview>(page, "/leave/requests/preview", {
      leave_type_id: leaveType.id,
      start_date: first,
      end_date: second,
      start_half: "first",
      end_half: "second",
    });
    if (Number(preview.days) === 2 && preview.overlaps_own.length === 0 && preview.can_apply) {
      return [first, second];
    }
  }
  throw new Error("Priya has no two free working days in the coming months.");
}

/** Picks `date` in the apply drawer's range picker, moving to its month first. */
async function pickDay(drawer: Locator, date: string) {
  const grid = drawer.getByRole("grid", { name: `Pick dates in ${MONTH.format(at(date))}` });
  for (let step = 0; step < 12 && !(await grid.isVisible()); step += 1) {
    await drawer.getByRole("button", { name: "Next month" }).click();
  }
  await grid.getByRole("button", { name: new RegExp(`^${longDay(date)}`) }).click();
}

/** The balance a leave tile shows, as a number. */
async function balanceOf(tile: Locator): Promise<number> {
  return Number(await tile.getAttribute("data-balance"));
}

test("Priya's leave reaches Arjun's open inbox live, Arjun approves it with a stamp, and Priya sees it land", async ({ browser }) => {
  test.setTimeout(180_000);
  const arjunContext = await browser.newContext();
  const priyaContext = await browser.newContext();
  const arjun = await arjunContext.newPage();
  const priya = await priyaContext.newPage();
  let applied: OwnRequest | undefined;

  try {
    // Arjun signs in, glances at the Command Center and opens the inbox.
    await arjun.goto("/login");
    await expectAccessibleInBothThemes(arjun);
    await chooseDemoPerson(arjun, "arjun");
    await expect(arjun.getByTestId("my-approvals")).toBeVisible();
    await expectAccessibleInBothThemes(arjun);

    await arjun.goto("/app/approvals");
    await expect(arjun.getByRole("heading", { level: 1, name: "Approvals" })).toBeVisible();
    const count = arjun.getByTestId("inbox-count");
    await expect(count).toHaveAttribute("data-count", /^\d+$/);
    const waitingBefore = Number(await count.getAttribute("data-count"));
    if (waitingBefore > 0) {
      await expect(arjun.getByTestId("approval-card").getByTestId("impact-brief")).toBeVisible();
    }
    await expectAccessibleInBothThemes(arjun);
    // News reaches an open page through its live connection, so it must be up before Priya acts.
    await expect(arjun.getByTestId("notification-bell")).toHaveAttribute("data-stream", "open", { timeout: 15_000 });

    // Priya signs in, and the dates come from the API.
    await chooseDemoPerson(priya, "priya");
    await expect(priya.getByTestId("whos-out")).toBeVisible();
    await expectAccessibleInBothThemes(priya);
    await priya.goto("/app/leave");
    await expect(priya.getByRole("heading", { level: 1, name: "Leave" })).toBeVisible();
    const types = await apiGet<LeaveType[]>(priya, "/leave/types");
    const casual = types.find((type) => type.code === "CL" && type.active);
    expect(casual, "an active casual leave type").toBeTruthy();
    const leaveType = casual as LeaveType;
    const [first, second] = await nextTwoFreeWorkingDays(priya, leaveType);
    test.info().annotations.push({ type: "dates", description: `${first} and ${second}` });

    const balance = priya.getByTestId(`balance-${leaveType.code}`);
    await expect(balance).toHaveAttribute("data-balance", /\d/);
    const balanceBefore = await balanceOf(balance);
    await expectAccessibleInBothThemes(priya);

    // Priya applies, with the live preview, in the drawer.
    await priya.getByRole("button", { name: "Apply for leave" }).click();
    const drawer = priya.getByRole("dialog", { name: "Apply for leave" });
    await expect(drawer).toBeVisible();
    await drawer.getByLabel("Type of leave").selectOption(leaveType.id);
    await pickDay(drawer, first);
    await pickDay(drawer, second);
    await expect(drawer.getByTestId("preview-days")).toHaveText("2");
    await drawer.getByLabel("Reason").fill("Family visit");
    const send = drawer.getByTestId("send-leave-request");
    await expect(send).toHaveText("Send request (2 days)");
    await expectAccessibleInBothThemes(priya);
    await send.click();
    await expect(drawer).toBeHidden();

    const mine = await apiGet<{ items: OwnRequest[] }>(priya, "/leave/requests?mine=true&limit=20");
    applied = mine.items.find((request) => request.start_date === first && request.end_date === second && request.status === "pending");
    expect(applied, "the request Priya just sent").toBeTruthy();
    const code = (applied as OwnRequest).code;
    const row = priya.locator(`[data-testid="leave-request"][data-code="${code}"]`);
    await expect(row).toHaveAttribute("data-status", "pending");

    // Arjun's inbox, open all along, shows it without a reload.
    const subject = `${leaveType.name}, ${shortDay(first)} to ${shortDay(second)} (2 days)`;
    const queued = arjun.getByTestId("inbox-item").filter({ hasText: "Priya Nair" }).filter({ hasText: subject });
    await expect(queued).toBeVisible({ timeout: 30_000 });
    await expect(count).toHaveAttribute("data-count", String(waitingBefore + 1));

    // Arjun brings it to the top and reads its impact brief. (The card it replaces may still be
    // fading back into the stack for a moment, so the card is found by what it is about.)
    await queued.getByRole("button").click();
    const card = arjun.getByTestId("approval-card").filter({ hasText: subject });
    await expect(card.getByTestId("approval-subject")).toHaveText(subject);
    await expect(card.getByTestId("impact-brief")).toContainText("Lowest coverage");
    await expectAccessibleInBothThemes(arjun);

    // Priya's page must be listening too, to hear the decision.
    const bell = priya.getByTestId("notification-bell");
    await expect(bell).toHaveAttribute("data-stream", "open", { timeout: 15_000 });
    const unreadBefore = Number(await bell.getAttribute("data-unread"));

    // The stamp lands, then the card leaves and the counter ticks back.
    await card.getByRole("button", { name: "Approve" }).click();
    const stamp = arjun.getByTestId("stamp");
    await expect(stamp).toBeVisible();
    await expect(stamp).toHaveAttribute("data-decision", "approve");
    await expect(queued).toHaveCount(0);
    await expect(count).toHaveAttribute("data-count", String(waitingBefore));

    // Priya sees the notification arrive and the balance drop, without a reload.
    await expect.poll(async () => Number(await bell.getAttribute("data-unread")), { timeout: 30_000 }).toBeGreaterThan(unreadBefore);
    await expect.poll(() => balanceOf(balance), { timeout: 30_000 }).toBe(balanceBefore - 2);
    await expect(row).toHaveAttribute("data-status", "approved");

    await bell.click();
    const notifications = priya.getByRole("dialog", { name: "Notifications" });
    await expect(notifications.getByTestId("notification").filter({ hasText: `Your leave ${code} was approved` })).toBeVisible();
    await expectAccessibleInBothThemes(priya);
    await notifications.getByRole("button", { name: "Close" }).click();
    await expect(notifications).toBeHidden();

    // Priya cancels it, which gives the days back: the next run starts from the same place.
    await row.getByRole("button", { name: /^Cancel:/ }).click();
    const confirm = priya.getByRole("alertdialog");
    await expectAccessibleInBothThemes(priya);
    await confirm.getByRole("button", { name: "Yes, cancel it" }).click();
    await expect(row).toHaveAttribute("data-status", "cancelled");
    await expect.poll(() => balanceOf(balance), { timeout: 30_000 }).toBe(balanceBefore);
  } finally {
    // If the journey stopped halfway, the leave is cancelled here instead, so it never blocks the next run.
    if (applied) {
      const latest = await apiGet<{ items: OwnRequest[] }>(priya, "/leave/requests?mine=true&limit=20");
      const left = latest.items.find((request) => request.id === applied?.id && (request.status === "pending" || request.status === "approved"));
      if (left) {
        await apiPost(priya, `/leave/requests/${left.id}/cancel`);
      }
    }
    await arjunContext.close();
    await priyaContext.close();
  }
});
