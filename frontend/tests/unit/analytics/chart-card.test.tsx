import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ChartCards } from "@/components/copilot/chart-card";
import type { RunChart } from "@/lib/copilot/events";

import { attritionBar, headcountLine } from "../charts/fixtures";
import { QUESTION, SQL } from "./support";

function chartEvent(taskId: string, seq: number, data = attritionBar, rowCount = data.rows.length): RunChart {
  return {
    type: "chart",
    seq,
    ts: "2026-12-14T09:30:00Z",
    task_id: taskId,
    question: QUESTION,
    sql: SQL,
    // Parsed events always carry `y`: the schema defaults it.
    chart: { ...data.spec, y: data.spec.y ?? [] },
    columns: [...data.columns],
    rows: data.rows.map((row) => [...row]),
    row_count: rowCount,
  };
}

describe("Vera's chart cards", () => {
  it("draws each task's chart with its SQL and a way to ask it again in Analytics", async () => {
    render(<ChartCards charts={[chartEvent("t1", 4), chartEvent("t2", 9, headcountLine)]} />);

    const list = screen.getByRole("list", { name: "Charts in this answer" });
    const cards = within(list).getAllByTestId("chart-card");
    expect(cards.map((card) => card.getAttribute("data-task"))).toEqual(["t1", "t2"]);

    const first = cards[0]!;
    const figure = await within(first).findByRole("figure", { name: "Leavers by department" });
    expect(within(figure).getByRole("heading", { level: 4 }).textContent).toBe("Leavers by department");
    expect(first.textContent).toContain("2 rows");
    expect((await within(first).findByTestId("sql-text")).textContent).toContain("analytics.attrition_monthly");
    const open = within(first).getByRole("link", { name: "Open in Analytics: Leavers by department" });
    expect(new URL(open.getAttribute("href")!, "http://localhost").searchParams.get("q")).toBe(QUESTION);
    expect(await within(cards[1]!).findByRole("figure", { name: "Headcount by month" })).toBeTruthy();
  });

  it("says how many rows Vera was sent when the answer had more", () => {
    render(<ChartCards charts={[chartEvent("t1", 4, attritionBar, 1_250)]} />);
    expect(screen.getByTestId("chart-card").textContent).toContain("2 of 1,250 rows");
  });
});
