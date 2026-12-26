import { expect, test, type Locator, type Page } from "@playwright/test";

import { chooseDemoPerson, expectAccessibleInBothThemes, openVera } from "./support";

/*
 * Journey 10: Ask your data.
 *
 * Meera (HR) opens Analytics, and the six dashboards draw the numbers the
 * API gives them. Meera asks for attrition by department over the last two
 * quarters: the SQL behind the answer reads the attrition view from
 * 1 April 2026 up to 1 October 2026, and the bar chart's table holds the
 * API's rows. Meera pins it, and the Command Center shows the pin. Arjun, a
 * manager, sees five dashboards (payroll cost is HR's alone); asking for
 * headcount by department gets them one row, their own department, counting
 * the people in their part of the org. Meera asks Vera the attrition
 * question and the chart card holds the same rows. Then Meera unpins it.
 *
 * Every number is read from the API, never typed: the tables keep each
 * value as the API sent it beside the formatted text, and the journey
 * compares those. The answers are the page's own responses.
 */

const ATTRITION = "Attrition by department, last two quarters";
const HEADCOUNT = "Headcount by department";

type Cell = string | number | boolean | null;

interface Result {
  rows: Cell[][];
  row_count: number;
}

interface DashboardTile {
  name: string;
  title: string;
  result: Result | null;
  problem: string | null;
}

interface Answer extends Result {
  id: string;
  status: string;
  sql: string | null;
  chart: { type: string; title: string } | null;
  columns: { name: string; kind: string }[];
}

interface Pin {
  id: string;
  title: string;
  sql: string;
  result: Result | null;
}

interface OrgNode {
  employee: { status: string; join_date: string };
  children: OrgNode[];
  has_more: boolean;
}

interface Me {
  employee: { id: string; department: { name: string } } | null;
}

async function apiGet<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`/api/proxy${path}`);
  expect(response.ok(), `GET ${path} answered ${response.status()}`).toBe(true);
  return (await response.json()) as T;
}

/** Rows as the page's tables keep them: each value as the API sent it. */
function asCells(rows: Cell[][]): string[][] {
  return rows.map((row) => row.map((cell) => (cell === null ? "" : String(cell))));
}

/** "2 rows", as the answer panel counts them. */
function rowsText(count: number): string {
  return count === 1 ? "1 row" : `${count.toLocaleString("en-IN")} rows`;
}

/** A chart's rows as its table holds them, opening "Show as table" first when it is closed. */
async function tableOf(figure: Locator): Promise<string[][]> {
  // A chart in Vera's drawer loads its code first; wait for it to be drawn.
  await expect(figure).toBeVisible();
  const closed = figure.locator("details:not([open]) > summary");
  if ((await closed.count()) > 0) {
    await closed.click();
  }
  const table = figure.getByRole("table");
  await expect(table).toBeVisible();
  return table
    .locator("tbody tr")
    .evaluateAll((rows) =>
      rows.filter((row) => row.querySelector("td[data-value]")).map((row) => Array.from(row.querySelectorAll("td"), (cell) => cell.getAttribute("data-value") ?? "")),
    );
}

/**
 * People employed today in a part of the org, as headcount counts them: the root and everyone
 * below them who has joined by `today` (an earlier journey hires someone who starts next month)
 * and not left.
 */
function countPeople(node: OrgNode, today: string): number {
  expect(node.has_more, "the whole part of the org fits in the tree's depth").toBe(false);
  const employed = node.employee.status !== "exited" && node.employee.join_date <= today;
  return (employed ? 1 : 0) + node.children.reduce((sum, child) => sum + countPeople(child, today), 0);
}

/** Checks the dashboards on the page against the API's, tile by tile and row by row; returns the API's. */
async function expectDashboards(page: Page, count: number): Promise<DashboardTile[]> {
  const { tiles } = await apiGet<{ tiles: DashboardTile[] }>(page, "/analytics/dashboards");
  expect(tiles).toHaveLength(count);
  const section = page.getByRole("region", { name: "Dashboards" });
  await expect(section.getByTestId("dashboard-tile")).toHaveCount(count);
  for (const tile of tiles) {
    const item = section.locator(`[data-dashboard="${tile.name}"]`);
    if (tile.result === null) {
      await expect(item).toContainText(tile.problem ?? "", { ignoreCase: true });
    } else if (tile.result.rows.length === 0) {
      await expect(item.getByRole("figure", { name: tile.title })).toContainText("No rows to show.");
    } else {
      expect(await tableOf(item.getByRole("figure", { name: tile.title })), tile.name).toEqual(asCells(tile.result.rows));
    }
  }
  return tiles;
}

/** Asks Ask your data `question` and returns the API's answer, as the page received it, and the panel showing it. */
async function ask(page: Page, question: string): Promise<{ answer: Answer; panel: Locator }> {
  const box = page.getByRole("textbox", { name: "Your question" });
  await expect(box).toBeEditable();
  await box.fill(question);
  const reply = page.waitForResponse(
    (response) => response.request().method() === "POST" && new URL(response.url()).pathname === "/api/proxy/analytics/questions",
    { timeout: 90_000 },
  );
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const response = await reply;
  expect(response.ok(), `asking answered ${response.status()}`).toBe(true);
  const answer = (await response.json()) as Answer;
  const panel = page.getByTestId("analytics-answer");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("answer-row-count")).toHaveText(rowsText(answer.row_count));
  return { answer, panel };
}

test("Meera asks about attrition, pins the chart and asks Vera too; Arjun's answers cover their part of the org", async ({ browser }) => {
  test.setTimeout(300_000);
  const meeraContext = await browser.newContext();
  const arjunContext = await browser.newContext();
  const meera = await meeraContext.newPage();
  const arjun = await arjunContext.newPage();

  try {
    // Meera opens Analytics: six dashboards, each with the API's rows.
    await chooseDemoPerson(meera, "meera");
    await meera.goto("/app/analytics");
    await expect(meera.getByRole("heading", { level: 1, name: "Analytics" })).toBeVisible();
    await expectDashboards(meera, 6);

    // Meera asks about attrition; the SQL reads the attrition view over the two quarters.
    const { answer, panel } = await ask(meera, ATTRITION);
    expect(answer.status).toBe("answered");
    expect(answer.chart?.type).toBe("bar");
    expect(answer.rows.length).toBeGreaterThan(0);
    await panel.getByText("Show SQL").click();
    const sql = panel.getByTestId("sql-text");
    for (const part of ["analytics.attrition_monthly", "2026-04-01", "2026-10-01"]) {
      await expect(sql).toContainText(part);
    }

    // The bar chart's table lists the API's rows, department by department.
    const figure = panel.getByRole("figure", { name: answer.chart!.title });
    await expect(figure).toHaveAttribute("data-chart-type", "bar");
    expect(await tableOf(figure)).toEqual(asCells(answer.rows));
    for (const [department] of answer.rows) {
      await expect(figure.getByRole("table")).toContainText(String(department));
    }

    // With motion reduced, the chart fades in instead of growing.
    await meera.emulateMedia({ reducedMotion: "reduce" });
    const animations = await figure
      .locator("svg[data-chart-drawing] *")
      .evaluateAll((elements) => elements.map((element) => getComputedStyle(element).animationName).filter((name) => name !== "none"));
    expect(animations.length).toBeGreaterThan(0);
    for (const name of animations) {
      expect(name).toMatch(/fade/i);
    }
    await meera.emulateMedia({ reducedMotion: null });

    // Meera pins it.
    await panel.getByRole("button", { name: "Pin to Command Center" }).click();
    await expect(panel.getByRole("button", { name: "Pinned" })).toBeVisible();
    const pin = (await apiGet<Pin[]>(meera, "/analytics/pins")).find((item) => item.sql === answer.sql);
    expect(pin, "a pin of Meera's answer").toBeTruthy();
    expect(pin!.result?.rows).toEqual(answer.rows);
    await expectAccessibleInBothThemes(meera);

    // The Command Center shows the pinned chart, linked to Analytics.
    await meera.goto("/app");
    const pinned = meera.getByRole("region", { name: "Pinned charts" }).locator(`[data-pin="${pin!.id}"]`);
    await expect(pinned).toBeVisible();
    expect(await tableOf(pinned.getByRole("figure", { name: pin!.title }))).toEqual(asCells(pin!.result!.rows));
    await expect(pinned.getByRole("link", { name: `Open in Analytics: ${pin!.title}` })).toHaveAttribute("href", `/app/analytics?pin=${pin!.id}`);
    await expectAccessibleInBothThemes(meera);

    // Arjun sees five dashboards, payroll cost not among them.
    await chooseDemoPerson(arjun, "arjun");
    const me = await apiGet<Me>(arjun, "/auth/me");
    expect(me.employee, "Arjun's person record").toBeTruthy();
    const { clock } = await apiGet<{ clock: { today: string } }>(arjun, "/meta");
    const team = countPeople(await apiGet<OrgNode>(arjun, `/org/tree?root=${me.employee!.id}&depth=6`), clock.today);
    await arjun.goto("/app/analytics");
    const arjunTiles = await expectDashboards(arjun, 5);
    expect(arjunTiles.map((tile) => tile.name)).not.toContain("payroll_cost");
    await expect(arjun.locator('[data-dashboard="payroll_cost"]')).toHaveCount(0);

    // Their headcount question gets one row: their department, counting their part of the org.
    const { answer: headcount, panel: arjunPanel } = await ask(arjun, HEADCOUNT);
    expect(headcount.status).toBe("answered");
    expect(headcount.rows).toHaveLength(1);
    const department = headcount.columns.findIndex((column) => column.kind === "text");
    const count = headcount.columns.findIndex((column) => column.kind === "number");
    expect(headcount.rows[0]![department]).toBe(me.employee!.department.name);
    expect(Number(headcount.rows[0]![count])).toBe(team);
    expect(await tableOf(arjunPanel.getByRole("figure"))).toEqual(asCells(headcount.rows));

    // Meera asks Vera the attrition question; the chart card holds the same rows.
    await meera.goto("/app");
    const drawer = await openVera(meera);
    const message = drawer.getByRole("textbox", { name: "Message Vera" });
    await message.fill(ATTRITION);
    await message.press("Enter");
    const turn = drawer.getByTestId("vera-turn").filter({ has: meera.getByRole("heading", { name: ATTRITION }) });
    await expect(turn).toBeVisible();
    await expect(turn).toHaveAttribute("data-status", "completed", { timeout: 90_000 });
    const card = turn.getByTestId("chart-card");
    await expect(card).toHaveCount(1);
    expect(await tableOf(card.getByRole("figure"))).toEqual(asCells(answer.rows));
    await expect(card.getByTestId("sql-view")).toBeVisible();
    await expect(card.getByRole("link", { name: /^Open in Analytics/ })).toHaveAttribute("href", /^\/app\/analytics\?ask=1&q=/);
    await expectAccessibleInBothThemes(meera);
    await meera.keyboard.press("Escape");

    // Meera opens the pin from the Command Center and unpins it.
    await meera.goto("/app");
    await meera.getByRole("region", { name: "Pinned charts" }).getByRole("link", { name: `Open in Analytics: ${pin!.title}` }).click();
    await meera.waitForURL((url) => url.pathname === "/app/analytics" && url.searchParams.get("pin") === pin!.id);
    const focus = meera.getByRole("region", { name: "Pinned chart" });
    await expect(focus.getByRole("figure", { name: pin!.title })).toBeVisible();
    await expectAccessibleInBothThemes(meera);
    await focus.getByRole("button", { name: "Unpin from Command Center" }).click();
    await meera.waitForURL((url) => url.pathname === "/app/analytics" && !url.searchParams.has("pin"));
    await expect(meera.getByRole("region", { name: "Pinned chart" })).toHaveCount(0);
    expect((await apiGet<Pin[]>(meera, "/analytics/pins")).map((item) => item.id)).not.toContain(pin!.id);
    await meera.goto("/app");
    // The pinned charts stream in after the rest of the Command Center: wait for them before looking.
    await expect(meera.getByRole("region", { name: "Pinned charts" })).toBeVisible();
    await expect(meera.locator(`[data-pin="${pin!.id}"]`)).toHaveCount(0);
  } finally {
    await meeraContext.close();
    await arjunContext.close();
  }
});
