import { describe, expect, it } from "vitest";

import { FALLBACK, plottedValues, prepareChart, stackAt } from "@/lib/charts/data";
import { chartSpecSchema, resultCellSchema, resultColumnSchema } from "@/lib/charts/spec";

import { attritionBar, fallbackTable, headcountKpi, headcountLine, leaveStacked, locationPie, payrollArea, withSpec } from "./fixtures";

describe("the chart spec's schema", () => {
  it("reads the API's spec and fills the measures' default", () => {
    expect(chartSpecSchema.parse({ type: "table", title: "Rows" })).toEqual({ type: "table", title: "Rows", y: [] });
    expect(chartSpecSchema.parse(attritionBar.spec)).toMatchObject({ type: "bar", x: "department", y: ["leavers"] });
  });

  it("refuses an unknown chart type, a column of an unknown kind and a cell that is not a scalar", () => {
    expect(chartSpecSchema.safeParse({ type: "radar", title: "No" }).success).toBe(false);
    expect(resultColumnSchema.safeParse({ name: "x", kind: "json" }).success).toBe(false);
    expect(resultCellSchema.safeParse({ nested: true }).success).toBe(false);
    expect(resultCellSchema.safeParse(null).success).toBe(true);
  });
});

describe("preparing a chart from its rows", () => {
  it("makes bars: one category per department, in the rows' order", () => {
    const plot = prepareChart(attritionBar);
    expect(plot).toEqual({
      kind: "bar",
      categories: [
        { key: "Engineering", label: "Engineering" },
        { key: "Finance", label: "Finance" },
      ],
      series: [{ name: "Leavers", values: [1, 1] }],
      xLabel: "Department",
    });
  });

  it("makes a line of points in date order, with months in words", () => {
    const plot = prepareChart(withSpec(headcountLine, {}));
    expect(plot.kind).toBe("line");
    if (plot.kind !== "line") return;
    expect(plot.axis).toBe("date");
    expect(plot.grain).toBe("month");
    expect(plot.series[0]?.points[0]).toEqual({ x: Date.parse("2026-05-01T00:00:00Z"), y: 142, label: "May 2026" });
    const reversed = prepareChart({ ...headcountLine, rows: [...headcountLine.rows].reverse() });
    expect(reversed.kind === "line" && reversed.series[0]?.points.map((point) => point.y)).toEqual([142, 145, 147, 148, 150, 150]);
  });

  it("makes one area series per measure for wide rows", () => {
    const plot = prepareChart(payrollArea);
    expect(plot.kind === "area" && plot.series.map((series) => series.name)).toEqual(["Gross", "Employer"]);
  });

  it("splits long rows into one stacked series per value, empty where a month lacks one", () => {
    const plot = prepareChart(leaveStacked);
    expect(plot.kind).toBe("stacked_bar");
    if (plot.kind !== "stacked_bar") return;
    expect(plot.categories.map((category) => category.key)).toEqual(["2026-08-01", "2026-09-01"]);
    expect(plot.categories[0]?.label).toBe("Aug 2026");
    expect(plot.series).toEqual([
      { name: "Casual", values: [12, 9] },
      { name: "Sick", values: [4.5, 6] },
      { name: "Earned", values: [null, 10] },
    ]);
  });

  it("stacks positive values from zero and skips empty and negative ones", () => {
    const series = [
      { name: "A", values: [2] },
      { name: "B", values: [null] },
      { name: "C", values: [-1] },
      { name: "D", values: [3] },
    ];
    expect(stackAt(series, 0)).toEqual([
      { name: "A", position: 0, from: 0, to: 2 },
      { name: "D", position: 3, from: 2, to: 5 },
    ]);
  });

  it("makes slices for a ring", () => {
    expect(prepareChart(locationPie)).toEqual({
      kind: "pie",
      slices: [
        { label: "Bengaluru", value: 90 },
        { label: "Pune", value: 40 },
        { label: "Remote", value: 20 },
      ],
    });
  });

  it("reads one figure for a KPI", () => {
    expect(prepareChart(headcountKpi)).toEqual({ kind: "kpi", label: "Headcount", value: 150 });
  });

  it("keeps the API's table and its reason", () => {
    expect(prepareChart(fallbackTable)).toEqual({ kind: "table", reason: "A ring cannot show more than eight slices." });
  });

  it("says when there are no rows to draw", () => {
    expect(prepareChart({ ...attritionBar, rows: [] })).toEqual({ kind: "empty" });
  });

  it("lists every value it draws, for the axis", () => {
    expect(plottedValues(prepareChart(leaveStacked))).toEqual([12, 9, 4.5, 6, 10]);
    expect(plottedValues(prepareChart(fallbackTable))).toEqual([]);
  });
});

describe("falling back to a table when the rows do not fit", () => {
  it("when a named column is missing", () => {
    expect(prepareChart(withSpec(attritionBar, { x: "team" }))).toEqual({ kind: "table", reason: FALLBACK.missingColumn });
    expect(prepareChart(withSpec(attritionBar, { y: ["exits"] }))).toEqual({ kind: "table", reason: FALLBACK.missingColumn });
    expect(prepareChart(withSpec(attritionBar, { y: [] }))).toEqual({ kind: "table", reason: FALLBACK.missingColumn });
    expect(prepareChart(withSpec(leaveStacked, { series: "kind" }))).toEqual({ kind: "table", reason: FALLBACK.missingColumn });
  });

  it("when the measure is not a number", () => {
    expect(prepareChart(withSpec(attritionBar, { y: ["department"] }))).toEqual({ kind: "table", reason: FALLBACK.notNumeric });
  });

  it("when a line's axis is text or it has one point", () => {
    expect(prepareChart(withSpec(attritionBar, { type: "line" }))).toEqual({ kind: "table", reason: FALLBACK.badAxis });
    expect(prepareChart({ ...headcountLine, rows: headcountLine.rows.slice(0, 1) })).toEqual({ kind: "table", reason: FALLBACK.tooFew });
  });

  it("when there are too many categories or slices", () => {
    const many = { ...attritionBar, rows: Array.from({ length: 31 }, (_, index) => [`Team ${index}`, index]) };
    expect(prepareChart(many)).toEqual({ kind: "table", reason: FALLBACK.tooMany });
    const slices = { ...locationPie, rows: Array.from({ length: 9 }, (_, index) => [`Place ${index}`, index + 1]) };
    expect(prepareChart(slices)).toEqual({ kind: "table", reason: FALLBACK.tooMany });
  });

  it("when a ring would hold a negative or nothing at all", () => {
    expect(prepareChart({ ...locationPie, rows: [["Pune", -1], ["Remote", 3]] })).toEqual({ kind: "table", reason: FALLBACK.negative });
    expect(prepareChart({ ...locationPie, rows: [["Pune", 0]] })).toEqual({ kind: "table", reason: FALLBACK.negative });
  });

  it("reads numbers sent as text and ignores cells that hold none", () => {
    const plot = prepareChart({ ...attritionBar, rows: [["Engineering", "2"], ["Finance", null], ["Sales", "n/a"]] });
    expect(plot.kind === "bar" && plot.series[0]?.values).toEqual([2, null, null]);
  });
});
