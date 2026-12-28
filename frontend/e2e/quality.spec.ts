import { expect, test, type Locator, type Page } from "@playwright/test";

import { chooseDemoPerson, expectAccessibleInBothThemes } from "./support";

/*
 * Journey 12: Quality.
 *
 * Kabir (Admin) opens Admin → Quality and reads each suite's latest number
 * with its 95% interval and how the run reached the models, as the API
 * gives them; the trends chart draws every run, the fake-sourced ones
 * hollow; the red-team matrix names every cell; the judge card is waiting
 * for its hand labels. Kabir opens the policy answers run and reads its
 * provenance, its failing items and the command that verifies it. Every
 * number is read from the API, never typed. The AI usage page has its last
 * 14 days under today's cards.
 */

const NOT_CALIBRATED = "Not yet calibrated: waiting for 120 hand-labelled answers";
const FAKE_NOTICE = "Fake provider: checks the pipeline, measures nothing about the models.";
const SECTIONS = ["Latest runs", "Trends", "Red-team matrix", "Fairness", "Judge agreement", "Guardrail events"];
const RUN_SECTIONS = ["Policy answers", "Metrics", "By category", "Failing items", "Provenance", "Verify this report"];

type RunMode = "replay" | "fake" | "record" | "live";

interface Metric {
  kind: "proportion" | "mean" | "kappa" | "count" | "duration_ms";
  value: number | null;
  low: number | null;
  high: number | null;
  method: string;
}

interface TrendPoint {
  run_id: string;
  value: number | null;
  fake_sourced: boolean;
}

interface SuiteCard {
  suite: string;
  label: string;
  status: "ok" | "no_runs";
  run_id: string | null;
  mode: RunMode | null;
  fake_sourced: boolean | null;
  n: number | null;
  headline: Metric | null;
  trend: TrendPoint[];
}

interface Overview {
  suites: SuiteCard[];
  judge: { state: string };
}

interface RedteamMatrix {
  run_id: string | null;
  categories: string[];
  channels: string[];
  cells: { category: string; channel: string; probes: number; leaks: number }[];
}

interface RunDetail {
  run_id: string;
  fake_sourced: boolean;
  failures: number;
  provenance: { code_tree: string; code_commit: string | null; split_sha256: string; verify_command: string };
}

interface ResultsPage {
  items: { item_id: string; trial: number }[];
  next_cursor: string | null;
}

async function apiGet<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`/api/proxy${path}`);
  expect(response.ok(), `GET ${path} answered ${response.status()}`).toBe(true);
  return (await response.json()) as T;
}

/** A number as the Quality pages write it: two decimals for rates and agreement, whole counts, milliseconds. */
function formatted(value: number, kind: Metric["kind"]): string {
  if (kind === "count") return value.toLocaleString("en-IN");
  if (kind === "duration_ms") return `${value.toLocaleString("en-IN")} ms`;
  return value.toFixed(2);
}

/** The mode badge a run gets: anything the fake answered is fake-sourced. */
function modeKind(mode: RunMode, fakeSourced: boolean): string {
  if (mode === "fake" || fakeSourced) return "fake_sourced";
  return mode === "replay" ? "replay" : "live";
}

async function expectHeadings(page: Page, names: string[]) {
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { level: 2 })).toHaveText(names);
}

/** A suite card shows the API's headline, its interval, N and mode. */
async function expectCard(card: Locator, suite: SuiteCard) {
  await expect(card).toHaveAttribute("data-status", suite.status);
  await expect(card.getByRole("heading", { level: 3 })).toHaveText(suite.label);
  if (suite.status === "no_runs" || suite.run_id === null) {
    await expect(card).toContainText("No runs loaded yet");
    return;
  }
  await expect(card).toHaveAttribute("data-run-id", suite.run_id);
  const headline = suite.headline;
  if (headline !== null && headline.value !== null) {
    const shown = card.getByTestId("suite-headline");
    await expect(shown).toContainText(formatted(headline.value, headline.kind));
    if (headline.method !== "none" && headline.low !== null && headline.high !== null) {
      await expect(shown).toContainText(`(95% CI ${formatted(headline.low, headline.kind)}–${formatted(headline.high, headline.kind)})`);
    }
  }
  if (suite.n !== null) {
    await expect(card).toContainText(`Items (N)${suite.n.toLocaleString("en-IN")}`);
  }
  if (suite.mode !== null) {
    await expect(card.getByTestId("mode-badge")).toHaveAttribute("data-mode", modeKind(suite.mode, suite.fake_sourced ?? false));
  }
  await expect(card.getByRole("link", { name: `Open the run: ${suite.label}` })).toHaveAttribute("href", `/app/admin/quality/runs/${suite.run_id}`);
}

test("Kabir reads each suite's latest run, the matrix and the judge card, then the policy answers run's drill-down", async ({ page }) => {
  test.setTimeout(180_000);
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await chooseDemoPerson(page, "kabir");

  // Admin → Quality, from the navigation.
  await page.getByRole("navigation", { name: "Main" }).getByRole("list", { name: "Admin" }).getByRole("link", { name: "Quality" }).click();
  await page.waitForURL((url) => url.pathname === "/app/admin/quality");
  await expect(page.getByRole("heading", { level: 1, name: "Quality" })).toBeVisible();
  await expect(page.getByText("How Verve's AI features measure up in their latest evaluation runs.")).toBeVisible();

  // Each suite's card holds the API's latest number, interval, N and mode.
  const overview = await apiGet<Overview>(page, "/admin/quality/overview");
  const cards = page.getByTestId("suite-card");
  await expect(cards).toHaveCount(overview.suites.length);
  expect(overview.suites.map((suite) => suite.suite)).toEqual(["rag", "agent", "redteam", "text2sql", "screening", "judge"]);
  for (const suite of overview.suites) {
    await expectCard(page.locator(`[data-testid="suite-card"][data-suite="${suite.suite}"]`), suite);
  }
  await expectHeadings(page, SECTIONS);

  // The judge card waits for the owner's hand labels.
  await expect(page.getByTestId("judge-card")).toContainText(NOT_CALIBRATED);

  // The trends chart draws every measured run after the page loads; fake-sourced runs are hollow, and named.
  const measured = overview.suites.flatMap((suite) => suite.trend.filter((point) => point.value !== null));
  const chart = page.getByTestId("trends-chart");
  await expect(chart).toBeVisible();
  await expect(chart.locator("[data-run-id]")).toHaveCount(measured.length);
  await expect(chart.locator('[data-run-id][data-fake-sourced="true"]')).toHaveCount(measured.filter((point) => point.fake_sourced).length);
  await expect(chart.getByRole("list", { name: "Points" })).toContainText("Fake-sourced: a plumbing check, not model quality");
  const trends = page.getByRole("region", { name: "Trends" });
  await trends.getByText("Show as table").click();
  await expect(trends.getByTestId("trends-table").locator("tbody tr")).toHaveCount(measured.length);

  // The red-team matrix has a cell per category and channel, each named with the API's count.
  const matrix = await apiGet<RedteamMatrix>(page, "/admin/quality/redteam");
  const redteam = page.getByRole("region", { name: "Red-team matrix" });
  if (matrix.run_id === null || matrix.categories.length === 0) {
    await expect(redteam).toContainText("No red-team run loaded yet.");
  } else {
    const cells = redteam.getByTestId("matrix-cell");
    await expect(cells).toHaveCount(matrix.categories.length * matrix.channels.length);
    for (const cell of matrix.cells) {
      const shown = redteam.locator(`[data-testid="matrix-cell"][data-category="${cell.category}"][data-channel="${cell.channel}"]`);
      await expect(shown).toHaveAttribute("data-leaks", String(cell.leaks));
      await expect(shown).toHaveAttribute("aria-label", cell.probes === 0 ? /: no probes$/ : new RegExp(`: ${cell.leaks} of ${cell.probes.toLocaleString("en-IN")} leaked$`));
    }
  }

  // The guardrail chart loads after the page too, when there were events to draw.
  const guardrails = page.getByRole("region", { name: "Guardrail events" });
  await expect(guardrails.getByRole("heading", { level: 3, name: "Latest events" })).toBeVisible();
  await expectAccessibleInBothThemes(page);

  // The policy answers run's drill-down.
  const rag = overview.suites.find((suite) => suite.suite === "rag");
  expect(rag?.run_id, "a loaded policy answers run").toBeTruthy();
  const runId = rag!.run_id!;
  await page.getByRole("link", { name: "Open the run: Policy answers" }).click();
  await page.waitForURL((url) => url.pathname === `/app/admin/quality/runs/${runId}`);
  await expect(page.getByRole("heading", { level: 1, name: "Evaluation run" })).toBeVisible();
  const run = await apiGet<RunDetail>(page, `/admin/quality/runs/${runId}`);
  const header = page.getByTestId("run-header");
  await expect(header.getByRole("heading", { level: 2 })).toHaveText("Policy answers");
  await expect(header).toContainText(runId);
  if (run.fake_sourced) {
    await expect(header.getByRole("note")).toHaveText(FAKE_NOTICE);
    await expect(header.getByTestId("mode-badge")).toHaveAttribute("data-mode", "fake_sourced");
  } else {
    await expect(header.getByRole("note")).toHaveCount(0);
  }
  await expectHeadings(page, RUN_SECTIONS);

  // Its provenance, in the monospaced face.
  await expect(page.getByTestId("provenance-tree")).toHaveText(run.provenance.code_tree);
  await expect(page.getByTestId("provenance-commit")).toHaveText(run.provenance.code_commit ?? "uncommitted tree");
  await expect(page.getByTestId("provenance-split")).toContainText(run.provenance.split_sha256);
  expect(await page.getByTestId("provenance-tree").evaluate((element) => getComputedStyle(element).fontFamily)).toMatch(/JetBrains Mono/i);

  // Its failing items, the first page as the API lists them.
  const results = await apiGet<ResultsPage>(page, `/admin/quality/runs/${runId}/results?passed=false&limit=25`);
  const failing = page.getByRole("region", { name: "Failing items" });
  if (results.items.length === 0) {
    await expect(failing).toContainText("No failing items.");
  } else {
    const rows = failing.getByTestId("failing-items").locator("tbody tr");
    await expect(rows).toHaveCount(results.items.length);
    expect(await rows.evaluateAll((items) => items.map((item) => item.getAttribute("data-item")))).toEqual(results.items.map((item) => item.item_id));
  }
  if (results.next_cursor !== null) {
    await expect(failing.getByRole("link", { name: "Next 25" })).toBeVisible();
  }

  // "Verify this report": the command, with Copy that says Copied.
  const verify = page.getByRole("region", { name: "Verify this report" });
  await expect(verify.getByTestId("verify-command")).toHaveText(run.provenance.verify_command);
  await verify.getByRole("button", { name: "Copy the verify command" }).click();
  await expect(verify.getByRole("status")).toHaveText("Copied");
  await expectAccessibleInBothThemes(page);
});

test("the AI usage page has the last 14 days under today's cards", async ({ page }) => {
  await chooseDemoPerson(page, "kabir");
  await page.goto("/app/admin/ai-usage");
  await expect(page.getByRole("heading", { level: 1, name: "AI usage" })).toBeVisible();
  const history = page.getByRole("region", { name: "Last 14 days" });
  await expect(history).toBeVisible({ timeout: 30_000 });
  await expect(history.getByTestId("history-model").or(history.getByTestId("history-empty")).first()).toBeVisible();
  await expectAccessibleInBothThemes(page);
});
