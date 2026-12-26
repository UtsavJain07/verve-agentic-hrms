import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ChartView } from "@/components/charts/chart-view";
import type { ChartData } from "@/lib/charts/spec";

import { attritionBar, EVERY_TYPE, fallbackTable, headcountKpi, leaveStacked, locationPie, payrollArea, withSpec } from "./fixtures";

function renderChart(data: ChartData, id = "chart", extra: { headingLevel?: 2 | 3 | 4; rolling?: boolean } = {}) {
  return render(<ChartView id={id} spec={data.spec} columns={data.columns} rows={data.rows} {...extra} />);
}

/** The rows of the figure's data table, as their cells' text. */
function tableRows(figure: HTMLElement): string[][] {
  const table = within(figure).getByRole("table", { hidden: true });
  return within(table)
    .getAllByRole("row", { hidden: true })
    .map((row) => [...row.querySelectorAll("th, td")].map((cell) => cell.textContent ?? ""));
}

describe("ChartView draws every chart type with a name and a data table", () => {
  it.each(Object.entries(EVERY_TYPE))("%s", (type, data) => {
    renderChart(data, `chart-${type}`);
    const figure = screen.getByRole("figure", { name: new RegExp(`^${data.spec.title}`) });
    expect(figure.getAttribute("data-chart-type")).toBe(type);
    if (type !== "kpi" && type !== "table") {
      // Named by its summary: a sentence that starts with the kind of chart and its title.
      const drawing = within(figure).getByRole("img", { name: new RegExp(`^\\w[\\w ]* chart, ${data.spec.title}`) });
      expect(drawing.getAttribute("aria-labelledby")).toBe(`chart-${type}-summary`);
    }
    const rows = tableRows(figure);
    expect(rows).toHaveLength(data.rows.length + 1);
  });
});

describe("ChartView", () => {
  it("draws a bar per department, named by what it shows, and lists the rows in its table", () => {
    renderChart(attritionBar, "attrition", { headingLevel: 3 });
    screen.getByRole("heading", { level: 3, name: "Leavers by department" });
    const figure = screen.getByRole("figure", { name: "Leavers by department" });
    within(figure).getByRole("img", { name: "Bar chart, Leavers by department, by department: Engineering 1, Finance 1." });
    expect(figure.querySelectorAll("[data-category]")).toHaveLength(2);
    expect(figure.querySelectorAll("path[d]")).toHaveLength(2);
    screen.getByText("Show as table");
    expect(tableRows(figure)).toEqual([
      ["Department", "Leavers"],
      ["Engineering", "1"],
      ["Finance", "1"],
    ]);
    // One series: no legend.
    expect(within(figure).queryByRole("list", { name: "Legend" })).toBeNull();
  });

  it("gives each column a tooltip with its value", () => {
    const { container } = renderChart(attritionBar);
    const tips = [...container.querySelectorAll("rect > title")].map((title) => title.textContent);
    expect(tips).toEqual(["Engineering: 1", "Finance: 1"]);
  });

  it("names every series in a legend when there are several", () => {
    renderChart(leaveStacked);
    const legend = screen.getByRole("list", { name: "Legend" });
    expect(within(legend).getAllByRole("listitem").map((item) => item.textContent)).toEqual(["Casual", "Sick", "Earned"]);
    const figure = screen.getByRole("figure");
    expect(tableRows(figure)[0]).toEqual(["Month", "Leave type", "Days (days)"]);
  });

  it("draws lines that draw themselves in, with an end dot per series", () => {
    const { container } = renderChart(payrollArea);
    expect(container.querySelectorAll("path[pathLength='1']")).toHaveLength(2);
    expect(container.querySelectorAll("circle")).toHaveLength(2);
    screen.getByRole("img", { name: /^Area chart, Payroll cost by month: Gross from / });
    expect(tableRows(screen.getByRole("figure"))[1]).toEqual(["Aug 2026", "₹2,14,50,000", "₹18,20,000"]);
  });

  it("draws a ring with a slice per place and a legend with each value and share", () => {
    const { container } = renderChart(locationPie);
    expect(container.querySelectorAll("circle[pathLength='100']")).toHaveLength(3);
    const legend = screen.getByRole("list", { name: "Legend" });
    expect(within(legend).getAllByRole("listitem")[0]?.textContent).toBe("Bengaluru90 · 60%");
  });

  it("shows a KPI as one large figure, rolling only when asked", () => {
    const { container, unmount } = renderChart(headcountKpi);
    expect(screen.getByRole("figure", { name: "Headcount today" }).textContent).toContain("150");
    expect(container.querySelector("[data-chart-drawing='kpi']")?.textContent).toBe("150Headcount");
    unmount();
    renderChart(headcountKpi, "rolling", { rolling: true });
    // The ticker gives screen readers the plain number and hides the rolling digits.
    screen.getByText("150", { selector: ".sr-only" });
  });

  it("shows the API's table with its reason, and no disclosure", () => {
    renderChart(fallbackTable);
    const figure = screen.getByRole("figure");
    expect(figure.textContent).toContain("A ring cannot show more than eight slices.");
    expect(screen.queryByText("Show as table")).toBeNull();
    expect(tableRows(figure)).toEqual([
      ["Grade", "Headcount"],
      ["L1", "20"],
      ["L2", "35"],
    ]);
  });

  it("falls back to a table, with the reason, when the spec does not fit the rows", () => {
    renderChart(withSpec(attritionBar, { x: "team" }));
    const figure = screen.getByRole("figure");
    expect(figure.getAttribute("data-chart-kind")).toBe("table");
    expect(figure.textContent).toContain("The chart names a column this answer does not have");
    expect(within(figure).queryByRole("img")).toBeNull();
  });

  it("says when there are no rows", () => {
    renderChart({ ...attritionBar, rows: [] });
    screen.getByText("No rows to show.");
  });

  it("keeps ids apart for two charts on one page", () => {
    render(
      <>
        <ChartView id="one" spec={attritionBar.spec} columns={attritionBar.columns} rows={attritionBar.rows} />
        <ChartView id="two" spec={attritionBar.spec} columns={attritionBar.columns} rows={attritionBar.rows} />
      </>,
    );
    const ids = [...document.querySelectorAll("[id]")].map((element) => element.id);
    expect(new Set(ids).size).toBe(ids.length);
  });
});
