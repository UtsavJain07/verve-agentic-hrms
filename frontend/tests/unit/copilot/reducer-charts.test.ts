import { describe, expect, it } from "vitest";

import { parseRunEvent, SPECIALISTS, type RunChart, type RunEvent } from "@/lib/copilot/events";
import { stepLabel } from "@/lib/copilot/graph";
import { foldEvents, reduceTurn } from "@/lib/copilot/reducer";

import { attritionBar, headcountLine } from "../charts/fixtures";
import { completed, delta, nodeStarted, resetSeq, toolCalled, toolReturned } from "../../support/copilot";

/*
 * Vera's analytics answers: a `chart` event arrives right after the tool that
 * produced it and before the answer's sentences, and the turn keeps one chart
 * per task of the plan.
 */

const QUESTION = "Attrition by department, last two quarters";
const ATTRITION_SQL =
  "SELECT department, sum(leavers) AS leavers FROM analytics.attrition_monthly WHERE month >= DATE '2026-04-01' AND month < DATE '2026-10-01' GROUP BY department ORDER BY leavers DESC, department LIMIT 1000";

function chartEvent(seq: number, overrides: Partial<RunChart> = {}): RunChart {
  return {
    type: "chart",
    seq,
    ts: "2026-10-22T04:30:00Z",
    task_id: "t1",
    question: QUESTION,
    sql: ATTRITION_SQL,
    chart: { ...attritionBar.spec, y: attritionBar.spec.y ?? [] },
    columns: [...attritionBar.columns],
    rows: attritionBar.rows.map((row) => [...row]),
    row_count: attritionBar.rows.length,
    ...overrides,
  };
}

/** The attrition question routed to the analytics specialist: the tool, its chart, the answer. */
function attritionLog(): RunEvent[] {
  resetSeq();
  const before = [
    nodeStarted("specialist", { specialist: "analytics", task_id: "t1" }),
    toolCalled("ask_data", { question: QUESTION }, "call-ask"),
    toolReturned("call-ask", "Engineering: 1 leaver; Finance: 1 leaver"),
  ];
  const chart = chartEvent(before.length + 1);
  resetSeq(chart.seq);
  return [...before, chart, delta(0, "Engineering and Finance each lost one person."), completed("answered")];
}

function frame(event: unknown, name = "chart") {
  return { event: name, data: JSON.stringify(event), id: null };
}

describe("the analytics specialist", () => {
  it("is one of Vera's specialists, named like the others in the graph", () => {
    expect(SPECIALISTS).toContain("analytics");
    expect(stepLabel({ node: "specialist", specialist: "analytics" })).toBe("Analytics specialist");
  });
});

describe("reading a chart event", () => {
  it("reads the spec, the SQL, the columns and the rows", () => {
    const event = chartEvent(4);
    expect(parseRunEvent(frame(event))).toEqual(event);
  });

  it("fills the spec's defaults", () => {
    const { chart, ...rest } = chartEvent(4);
    const parsed = parseRunEvent(frame({ ...rest, chart: { type: "table", title: chart.title } }));
    expect(parsed?.type === "chart" && parsed.chart).toEqual({ type: "table", title: chart.title, y: [] });
  });

  it("ignores a chart without its rows, with a cell that is not a scalar, or of an unknown type", () => {
    const withoutRows: Partial<RunChart> = chartEvent(4);
    delete withoutRows.rows;
    expect(parseRunEvent(frame(withoutRows))).toBeNull();
    expect(parseRunEvent(frame(chartEvent(4, { rows: [[{ nested: 1 } as unknown as string]] })))).toBeNull();
    expect(parseRunEvent(frame({ ...chartEvent(4), chart: { type: "radar", title: "No" } }))).toBeNull();
  });
});

describe("folding chart events into the turn", () => {
  it("keeps the chart, before the sentences that explain it", () => {
    const turn = foldEvents(attritionLog());
    expect(turn.charts).toHaveLength(1);
    expect(turn.charts[0]).toMatchObject({ task_id: "t1", question: QUESTION, row_count: 2 });
    expect(turn.charts[0]?.rows).toEqual([
      ["Engineering", 1],
      ["Finance", 1],
    ]);
    const chartAt = turn.events.findIndex((event) => event.type === "chart");
    const firstSentenceAt = turn.events.findIndex((event) => event.type === "answer.delta");
    expect(chartAt).toBeLessThan(firstSentenceAt);
    expect(turn.status).toBe("completed");
  });

  it("keeps one chart per task, in the order they came, and a chart sent again for a task replaces it", () => {
    const first = chartEvent(1, { task_id: "t1" });
    const second = chartEvent(2, { task_id: "t2", question: "Headcount by month", chart: { ...headcountLine.spec, y: ["headcount"] } });
    const again = chartEvent(3, { task_id: "t1", row_count: 3, rows: [["Engineering", 2], ["Finance", 1], ["Sales", 1]] });
    const turn = foldEvents([first, second, again]);
    expect(turn.charts.map((chart) => [chart.task_id, chart.seq])).toEqual([
      ["t2", 2],
      ["t1", 3],
    ]);
    expect(turn.charts[1]?.row_count).toBe(3);
  });

  it("changes nothing when a reconnect sends the chart again", () => {
    const log = attritionLog();
    const once = foldEvents(log);
    const chart = log.find((event) => event.type === "chart")!;
    expect(reduceTurn(once, chart)).toBe(once);
    expect(foldEvents([...log.slice(0, 4), ...log.slice(2)])).toEqual(once);
  });
});
