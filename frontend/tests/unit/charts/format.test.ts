import { describe, expect, it } from "vitest";

import {
  columnLabel,
  dateGrain,
  formatCell,
  formatCompact,
  formatDate,
  formatDateTick,
  formatMeasure,
  formatNumber,
  measureUnit,
  rowCountText,
  unitSuffix,
} from "@/lib/charts/format";

const at = (date: string) => Date.parse(`${date}T00:00:00Z`);

describe("numbers", () => {
  it("groups digits the Indian way", () => {
    expect(formatNumber(123456)).toBe("1,23,456");
    expect(formatNumber(12345678.25)).toBe("1,23,45,678.25");
    expect(formatNumber(999)).toBe("999");
    expect(formatNumber(-4500)).toBe("-4,500");
  });

  it("shortens large values in thousands, lakhs and crores", () => {
    expect(formatCompact(950)).toBe("950");
    expect(formatCompact(45_000)).toBe("45K");
    expect(formatCompact(12_50_000)).toBe("12.5L");
    expect(formatCompact(1_23_00_000)).toBe("1.2Cr");
    expect(formatCompact(-2_000)).toBe("-2K");
  });

  it("writes rupees whole from ₹100, and in paise below", () => {
    expect(formatMeasure(123456.4, "inr")).toBe("₹1,23,456");
    expect(formatMeasure(99.5, "inr")).toBe("₹99.5");
    expect(formatMeasure(2_14_50_000, "inr", { compact: true })).toBe("₹2.1Cr");
    expect(formatMeasure(-1500, "inr")).toBe("-₹1,500");
  });

  it("writes shares as percentages, a ratio times a hundred", () => {
    expect(formatMeasure(12.5, "percent")).toBe("12.5%");
    expect(formatMeasure(0.125, "ratio")).toBe("12.5%");
    expect(formatMeasure(0.0333, "ratio")).toBe("3.3%");
  });

  it("names days and minutes unless the axis says them", () => {
    expect(formatMeasure(1, "days")).toBe("1 day");
    expect(formatMeasure(4.5, "days")).toBe("4.5 days");
    expect(formatMeasure(4.5, "days", { bare: true })).toBe("4.5");
    expect(formatMeasure(45, "minutes")).toBe("45 min");
    expect(formatMeasure(1204, "count")).toBe("1,204");
    expect(formatMeasure(1204, null)).toBe("1,204");
    expect(formatMeasure(7, "furlongs")).toBe("7");
  });

  it("knows the catalogue's units and nothing else", () => {
    expect(measureUnit("inr")).toBe("inr");
    expect(measureUnit("furlongs")).toBeNull();
    expect(measureUnit(undefined)).toBeNull();
  });
});

describe("dates", () => {
  it("reads firsts of months as months", () => {
    expect(dateGrain(["2026-04-01", "2026-05-01"])).toBe("month");
    expect(dateGrain(["2026-04-01", "2026-04-02"])).toBe("day");
    expect(dateGrain(["not a date"])).toBe("day");
    expect(dateGrain([])).toBe("day");
  });

  it("writes a month or a day, in UTC so it never shifts a day", () => {
    expect(formatDate("2026-04-01", "month")).toBe("Apr 2026");
    expect(formatDate("2026-04-01")).toBe("1 Apr 2026");
    expect(formatDate("2026-10-31T23:30:00Z")).toBe("31 Oct 2026");
    expect(formatDate("Q2")).toBe("Q2");
  });

  it("labels month ticks with the year at the start and in January only", () => {
    expect(formatDateTick(at("2026-11-01"), "month", true)).toBe("Nov 2026");
    expect(formatDateTick(at("2026-12-01"), "month", false)).toBe("Dec");
    expect(formatDateTick(at("2027-01-01"), "month", false)).toBe("Jan 2027");
    expect(formatDateTick(at("2026-10-05"), "day", false)).toBe("5 Oct");
  });
});

describe("table cells and headings", () => {
  it("names columns in words", () => {
    expect(columnLabel("headcount_start")).toBe("Headcount start");
    expect(columnLabel("department")).toBe("Department");
    expect(columnLabel("__")).toBe("__");
  });

  it("writes each kind of cell", () => {
    expect(formatCell(null, "number")).toBe("–");
    expect(formatCell(true, "boolean")).toBe("Yes");
    expect(formatCell(false, "boolean")).toBe("No");
    expect(formatCell(123456, "number", "inr")).toBe("₹1,23,456");
    expect(formatCell(4.5, "number", "days")).toBe("4.5");
    expect(formatCell("2026-04-01", "date", null, "month")).toBe("Apr 2026");
    expect(formatCell("Engineering", "text")).toBe("Engineering");
  });

  it("adds word units to headings, never money or shares (their cells carry the sign)", () => {
    expect(unitSuffix("days")).toBe(" (days)");
    expect(unitSuffix("minutes")).toBe(" (minutes)");
    expect(unitSuffix("inr")).toBe("");
    expect(unitSuffix("count")).toBe("");
  });

  it("counts rows", () => {
    expect(rowCountText(1)).toBe("1 row");
    expect(rowCountText(2500)).toBe("2,500 rows");
  });
});
