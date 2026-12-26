import { describe, expect, it } from "vitest";

import { areaPath, barPath, charactersIn, labelInterval, linePath, ringArcs, SLICE_GAP, truncateLabel } from "@/lib/charts/geometry";
import { prepareChart } from "@/lib/charts/data";
import { summarise } from "@/lib/charts/summary";

import { attritionBar, headcountKpi, headcountLine, leaveStacked, locationPie, payrollArea } from "./fixtures";

describe("shapes", () => {
  it("rounds a bar at its data end and keeps it square on the baseline", () => {
    expect(barPath({ x: 10, y: 20, width: 20, height: 80 })).toBe("M10 100V24A4 4 0 0 1 14 20H26A4 4 0 0 1 30 24V100Z");
    expect(barPath({ x: 10, y: 100, width: 20, height: 30 }, "bottom")).toBe("M10 100H30V126A4 4 0 0 1 26 130H14A4 4 0 0 1 10 126Z");
    expect(barPath({ x: 0, y: 0, width: 10, height: 5 }, "none")).toBe("M0 0H10V5H0Z");
  });

  it("never rounds a bar more than half its width or its height", () => {
    expect(barPath({ x: 0, y: 0, width: 4, height: 1 })).toContain("A1 1");
  });

  it("draws a line through its points and closes an area down to the baseline", () => {
    const points = [
      { x: 0, y: 10 },
      { x: 5.556, y: 4 },
    ];
    expect(linePath(points)).toBe("M0 10L5.56 4");
    expect(areaPath(points, 20)).toBe("M0 10L5.56 4L5.56 20L0 20Z");
    expect(areaPath([], 20)).toBe("");
  });

  it("cuts long labels with an ellipsis", () => {
    expect(truncateLabel("Engineering", 20)).toBe("Engineering");
    expect(truncateLabel("People Operations", 8)).toBe("People…");
    expect(truncateLabel("Finance", 1)).toBe("…");
    expect(charactersIn(63)).toBe(10);
    expect(labelInterval(10, 31)).toBe(4);
    expect(labelInterval(40, 31)).toBe(1);
  });

  it("splits the ring into arcs in order, with a gap between slices", () => {
    const arcs = ringArcs([50, 25, 25]);
    expect(arcs.map((arc) => arc.start)).toEqual([0, 50, 75]);
    expect(arcs.map((arc) => arc.length)).toEqual([50 - SLICE_GAP, 25 - SLICE_GAP, 25 - SLICE_GAP]);
    expect(ringArcs([10])).toEqual([{ start: 0, length: 100 }]);
    expect(ringArcs([0, 0])).toEqual([
      { start: 0, length: 0 },
      { start: 0, length: 0 },
    ]);
  });
});

describe("summaries", () => {
  it("reads out a short bar chart value by value", () => {
    expect(summarise(prepareChart(attritionBar), "Leavers by department", "count")).toBe("Bar chart, Leavers by department, by department: Engineering 1, Finance 1.");
  });

  it("reads a line by its first, last and highest points", () => {
    const text = summarise(prepareChart(headcountLine), "Headcount by month", "count");
    expect(text).toMatch(/^Line chart, Headcount by month: Headcount from 142 in May 2026 to 150 in Oct 2026, highest 150 in Sept? 2026\.$/);
  });

  it("names the series of a split chart and its range", () => {
    const text = summarise(prepareChart(leaveStacked), "Leave days", "days");
    expect(text).toBe("Stacked bar chart, Leave days, by month for 2 values, split into Casual, Sick and Earned. Values run from 4.5 days to 12 days.");
    expect(summarise(prepareChart(payrollArea), "Payroll cost", "inr")).toContain("Gross from ₹2,14,50,000 in Aug 2026");
  });

  it("gives a ring's slices their shares and a KPI its value", () => {
    expect(summarise(prepareChart(locationPie), "Headcount by location", "count")).toBe("Ring chart, Headcount by location: Bengaluru 90 (60%), Pune 40 (27%), Remote 20 (13%).");
    expect(summarise(prepareChart(headcountKpi), "Headcount today", "count")).toBe("Headcount today: 150.");
  });

  it("says how many more values a long chart has", () => {
    const rows = Array.from({ length: 14 }, (_, index) => [`Team ${index}`, index]);
    expect(summarise(prepareChart({ ...attritionBar, rows }), "Teams", null)).toMatch(/ and 2 more\.$/);
  });
});
