import { expect, test } from "@playwright/test";

import { chooseDemoPerson, openVera } from "./support";

/*
 * A copilot answer reaches its trace in two clicks.
 *
 * The stack exports its spans to a stand-in for Langfuse on port 4318 (the
 * e2e trace overlay runs it beside the API), which also answers the trace
 * pages and says what it received. Meera asks Vera the question Ask your
 * data's journey recorded, from the Command Center in a new conversation,
 * as that journey did, so the run replays. "Inspect this run" opens the Run
 * Inspector; "Open in Langfuse" opens the run's trace page in a new tab,
 * and that page holds spans for the run. Nothing the stand-in received
 * carries the question's text, and every export it received had the shape
 * the tracing standard gives.
 */

const QUESTION = "Attrition by department, last two quarters";
const RECEIVER = "http://localhost:4318";
const TRACE_NAME = "Open this run's trace in Langfuse, opens in a new tab";

interface Received {
  requests: number;
  problems: string[];
  exports: { headers: Record<string, string>; raw: string }[];
}

test("Meera opens the trace of Vera's answer in two clicks, and the trace holds no text", async ({ browser }) => {
  test.setTimeout(180_000);
  // A new context: Vera opens on a new conversation, as when the question was recorded.
  const context = await browser.newContext();
  const page = await context.newPage();
  try {
    await chooseDemoPerson(page, "meera");
    await page.goto("/app");

    // Meera asks Vera; the answer comes from the recording.
    const drawer = await openVera(page);
    const message = drawer.getByRole("textbox", { name: "Message Vera" });
    await message.fill(QUESTION);
    await message.press("Enter");
    const turn = drawer.getByTestId("vera-turn").filter({ has: page.getByRole("heading", { name: QUESTION }) });
    await expect(turn).toBeVisible();
    await expect(turn).toHaveAttribute("data-status", "completed", { timeout: 90_000 });

    // First click: "Inspect this run".
    const inspect = turn.getByRole("link", { name: "Inspect this run" });
    const href = await inspect.getAttribute("href");
    const runId = /\/app\/vera\/runs\/([0-9a-f-]{36})$/.exec(href ?? "")?.[1];
    expect(runId, `the Inspector link (${href})`).toBeTruthy();
    const traceId = runId!.replace(/-/g, "");
    await inspect.click();
    await page.waitForURL(`**/app/vera/runs/${runId}`);
    const header = page.getByTestId("run-header");
    await expect(header).toBeVisible();

    // Second click: "Open in Langfuse", which opens the trace page in a new tab.
    const link = header.getByRole("link", { name: TRACE_NAME });
    await expect(link).toHaveText("Open in Langfuse");
    await expect(link).toHaveAttribute("target", "_blank");
    await expect(link).toHaveAttribute("rel", "noopener noreferrer");
    await expect(header.getByTestId("trace-id")).toContainText(traceId);
    const opened = context.waitForEvent("page");
    await link.click();
    const trace = await opened;
    await trace.waitForLoadState();
    expect(trace.url()).toBe(`${RECEIVER}/project/e2e-project/traces/${traceId}`);

    // The trace page holds the run's spans; the API exports them in batches, so it may take a moment.
    await expect(async () => {
      await trace.reload();
      await expect(trace.locator("body")).toHaveText(new RegExp(`^Trace ${traceId}: [1-9][0-9]* spans$`), { timeout: 2_000 });
    }).toPass({ timeout: 60_000 });

    // What the stand-in received: well-formed exports, and none carries the question.
    const response = await page.request.get(`${RECEIVER}/e2e/received`);
    expect(response.ok(), `the receiver answered ${response.status()}`).toBe(true);
    const received = (await response.json()) as Received;
    expect(received.exports.length).toBeGreaterThan(0);
    expect(received.problems).toEqual([]);
    const question = QUESTION.toLowerCase();
    for (const item of received.exports) {
      expect(item.raw.toLowerCase().includes(question), "an export holds the question's text").toBe(false);
    }
  } finally {
    await context.close();
  }
});
