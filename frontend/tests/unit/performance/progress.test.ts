import { describe, expect, it } from "vitest";

import { formatMeasure, formatPercent, goalProgress, keyResultProgress, parseMeasure } from "@/lib/performance/progress";

describe("key-result progress", () => {
  it("is how far the current value has come from the start toward the target", () => {
    expect(keyResultProgress("0.00", "20.00", "5.00")).toBe(25);
    expect(keyResultProgress(10, 30, 20)).toBe(50);
  });

  it("counts going down as progress when the target is below the start", () => {
    // Cut open bugs from 40 to 10: at 25, half the way is done.
    expect(keyResultProgress("40", "10", "25")).toBe(50);
    expect(keyResultProgress("40", "10", "45")).toBe(0);
  });

  it("is clamped to 0–100", () => {
    expect(keyResultProgress(0, 20, -5)).toBe(0);
    expect(keyResultProgress(0, 20, 30)).toBe(100);
    expect(keyResultProgress(0, 20, 20)).toBe(100);
  });

  it("rounds half up to one decimal, exactly", () => {
    expect(keyResultProgress(0, 3, 1)).toBe(33.3);
    expect(keyResultProgress(0, 3, 2)).toBe(66.7);
    // 1 of 2,000 is 0.05%: exactly on the boundary, so it rounds up.
    expect(keyResultProgress(0, 2000, 1)).toBe(0.1);
    // 0.1 + 0.2 would be 0.30000000000000004 in floating point; hundredths keep it exact.
    expect(keyResultProgress("0.10", "0.30", "0.20")).toBe(50);
  });

  it("is 0 for values that are not numbers or a start equal to the target", () => {
    expect(keyResultProgress("", "20", "5")).toBe(0);
    expect(keyResultProgress("abc", "20", "5")).toBe(0);
    expect(keyResultProgress(5, 5, 5)).toBe(0);
  });
});

describe("goal progress", () => {
  const kr = (start: number | string, target: number | string, current: number | string) => ({ start, target, current });

  it("is the mean of its key results, rounded half up to 0.1", () => {
    expect(goalProgress([kr("0.00", "20.00", "5.00"), kr(0, 20, 10)])).toBe(37.5);
    expect(goalProgress([kr(0, 3, 1), kr(0, 3, 2)])).toBe(50);
    expect(goalProgress([kr(0, 3, 1), kr(0, 3, 1), kr(0, 3, 1)])).toBe(33.3);
    expect(goalProgress([kr(0, 20, 20), kr(40, 10, 10), kr(0, 1, 5)])).toBe(100);
  });

  it("averages the key results' exact progress, not their rounded figures, and rounds once", () => {
    // 0.05 % and 0 %: each key result shows 0.1 and 0, yet the goal is at 0.025 %, so 0.
    expect(keyResultProgress(0, 2000, 1)).toBe(0.1);
    expect(goalProgress([kr(0, 2000, 1), kr(0, 10, 0)])).toBe(0);
    // 0.1 % and 0 % make exactly 0.05 %, which rounds up.
    expect(goalProgress([kr(0, 1000, 1), kr(0, 10, 0)])).toBe(0.1);
  });

  it("is 0 without key results", () => {
    expect(goalProgress([])).toBe(0);
  });
});

describe("numbers as people read them", () => {
  it("writes percentages with at most one decimal", () => {
    expect(formatPercent(58.3)).toBe("58.3%");
    expect(formatPercent(100)).toBe("100%");
    expect(formatPercent(0)).toBe("0%");
  });

  it("writes a value with its unit, a percent sign glued on", () => {
    expect(formatMeasure("12.50", "payslips")).toBe("12.5 payslips");
    expect(formatMeasure(45, "%")).toBe("45%");
    expect(formatMeasure(1250000, null)).toBe("12,50,000");
    expect(formatMeasure("3", " ")).toBe("3");
  });

  it("reads a typed value only when the API would store it", () => {
    expect(parseMeasure(" 12.5 ")).toBe(12.5);
    expect(parseMeasure("-3")).toBe(-3);
    expect(parseMeasure("1.234")).toBeNull();
    expect(parseMeasure("1e3")).toBeNull();
    expect(parseMeasure("")).toBeNull();
    expect(parseMeasure("1234567890123")).toBeNull();
  });
});
