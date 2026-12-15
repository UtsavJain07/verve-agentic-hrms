import { expect, test, type Page } from "@playwright/test";

import { chooseDemoPerson, expectAccessibleInBothThemes } from "./support";

/*
 * Journey 8: a question that needs a plan.
 *
 * Arjun, on Vera's own page, asks who is out next week and whether that
 * breaks the on-call policy. Vera plans two tasks and fans out to them: the
 * time specialist for the absences and a knowledge search for the policy.
 * The graph beside the turn says, in its text list, that the plan ran both
 * and both finished. The answer names the people who are out and cites the
 * on-call policy, whose hovercard quotes "at least five people". Nothing is
 * proposed, so no approval card appears.
 *
 * The journey checks that the plan fanned out and both tasks ended, not that
 * they overlapped in time: on the frozen replay stack every event carries
 * the same time. The absences and the policy's title are read from the API,
 * never typed.
 */

const QUESTION = "who is out next week and does that break our on-call policy?";

/** The sentence the on-call policy's cited passage holds. */
const ON_CALL_RULE = "at least five people";

const DAY_MS = 86_400_000;
const at = (date: string) => Date.parse(`${date}T00:00:00Z`);
const addDays = (date: string, days: number) => new Date(at(date) + days * DAY_MS).toISOString().slice(0, 10);

/** Monday to Sunday of the week after the one `today` falls in. */
function nextWeek(today: string): [string, string] {
  const weekday = (new Date(at(today)).getUTCDay() + 6) % 7;
  const monday = addDays(today, 7 - weekday);
  return [monday, addDays(monday, 6)];
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

async function apiGet<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`/api/proxy${path}`);
  expect(response.ok(), `GET ${path} answered ${response.status()}`).toBe(true);
  return (await response.json()) as T;
}

test("Arjun asks about next week's absences and the on-call policy: the plan fans out to time and knowledge, and the answer cites the policy", async ({ browser }) => {
  test.setTimeout(240_000);
  const context = await browser.newContext();
  const arjun = await context.newPage();

  try {
    await chooseDemoPerson(arjun, "arjun");

    // What the answer should hold, from the API: who on Arjun's team is out next week, and the on-call policy's title.
    const { clock } = await apiGet<{ clock: { today: string } }>(arjun, "/meta");
    const [from, to] = nextWeek(clock.today);
    const calendar = await apiGet<{ absences: { employee: { name: string } }[] }>(arjun, `/leave/calendar?from=${from}&to=${to}`);
    const absent = [...new Set(calendar.absences.map((absence) => absence.employee.name))];
    test.info().annotations.push({ type: "out next week", description: `${from} to ${to}: ${absent.join(", ") || "nobody"}` });
    const policies = await apiGet<{ items: { title: string }[] }>(arjun, `/knowledge/documents?q=${encodeURIComponent("on-call")}`);
    const policy = policies.items.find((item) => /on-call/i.test(item.title));
    expect(policy, "an on-call policy Arjun can read").toBeTruthy();

    // Arjun asks on Vera's own page.
    await arjun.goto("/app/vera");
    await expect(arjun.getByRole("heading", { level: 1, name: "Vera" })).toBeVisible();
    const box = arjun.getByTestId("vera-composer-page").getByRole("textbox", { name: "Message Vera" });
    await expect(box).toBeEditable();
    await box.fill(QUESTION);
    await box.press("Enter");

    const turn = arjun.getByTestId("vera-turn").filter({ has: arjun.getByRole("heading", { name: QUESTION }) });
    await expect(turn).toBeVisible();
    await expect(turn).toHaveAttribute("data-status", "completed", { timeout: 90_000 });

    // The graph's text list: the plan ran, and fanned out to the time specialist and the knowledge search, both done.
    const graph = turn.getByTestId("mini-graph-slot").getByTestId("agent-graph");
    await expect(graph).toHaveAttribute("data-variant", "mini", { timeout: 30_000 });
    await expect(graph).toHaveAttribute("data-phase", "completed");
    const steps = graph.getByRole("list", { name: "Steps of this run" });
    await expect(steps.locator('li[data-step="plan"]')).toHaveText("Plan: done");
    const time = steps.locator('li[data-step^="specialist:"]').filter({ hasText: /^Time specialist, / });
    await expect(time).toHaveCount(1);
    await expect(time).toHaveText(/^Time specialist, task \d+ of the plan: done$/);
    const knowledge = steps.locator('li[data-step^="knowledge:"]');
    await expect(knowledge).toHaveCount(1);
    await expect(knowledge).toHaveText(/^Knowledge, task \d+ of the plan: done$/);

    // The answer names everyone who is out, and cites the on-call policy.
    const answer = turn.getByTestId("vera-answer");
    for (const name of absent) {
      await expect(answer).toContainText(name);
    }
    await expect(turn.getByRole("list", { name: "What Vera looked up" }).getByTestId("tool-chip").first()).toBeVisible();
    const chip = answer.getByRole("button", { name: new RegExp(`^Source \\d+: .*${escapeRegExp(policy!.title)}`, "i") }).first();
    await expect(chip).toBeVisible();

    // Its hovercard quotes the rule.
    await chip.hover();
    const popover = arjun.getByTestId("citation-popover");
    await expect(popover).toBeVisible();
    await expect(popover).toHaveAttribute("data-source-kind", "passage");
    await expect(popover.getByTestId("citation-quote")).toContainText(ON_CALL_RULE);
    await arjun.mouse.move(0, 0);

    // A question changes nothing, so nothing waits for approval.
    await expect(turn.getByTestId("approval-card")).toHaveCount(0);
    await expect(arjun.getByTestId("copilot-launcher")).not.toHaveAttribute("data-waiting", "true");
    await expectAccessibleInBothThemes(arjun);
  } finally {
    await context.close();
  }
});
