import { describe, expect, it } from "vitest";

import { bandScale, linearScale, round2, timeScale } from "@/lib/charts/scales";
import { niceStep, niceTicks, timeTicks, valueTicks } from "@/lib/charts/ticks";

const at = (date: string) => Date.parse(`${date}T00:00:00Z`);
const iso = (time: number) => new Date(time).toISOString().slice(0, 10);

describe("scales", () => {
  it("maps a domain onto a range in a straight line, upside down for a value axis", () => {
    const y = linearScale([0, 10], [200, 0]);
    expect(y.map(0)).toBe(200);
    expect(y.map(10)).toBe(0);
    expect(y.map(2.5)).toBe(150);
    expect(y.map(20)).toBe(-200);
  });

  it("puts a domain of one value in the middle of the range", () => {
    expect(linearScale([5, 5], [0, 100]).map(5)).toBe(50);
  });

  it("rounds positions to hundredths", () => {
    expect(round2(1 / 3)).toBe(0.33);
    expect(linearScale([0, 3], [0, 1]).map(1)).toBe(0.33);
  });

  it("maps dates by their milliseconds", () => {
    const x = timeScale([at("2026-01-01"), at("2026-01-11")], [0, 100]);
    expect(x.map(at("2026-01-06"))).toBe(50);
  });

  it("gives each category an equal slot with air between, in order", () => {
    const band = bandScale(["a", "b", "c"], [0, 300], { paddingInner: 0.2, paddingOuter: 0.1 });
    expect(band.step).toBeCloseTo(300 / 3, 0);
    expect(band.bandwidth).toBeCloseTo(band.step * 0.8, 1);
    const a = band.start("a")!;
    const b = band.start("b")!;
    expect(b - a).toBeCloseTo(band.step, 1);
    expect(band.center("a")).toBeCloseTo(a + band.bandwidth / 2, 1);
    expect(band.start("missing")).toBeNull();
    expect(a).toBeGreaterThan(0);
    expect(band.start("c")! + band.bandwidth).toBeLessThan(300);
  });

  it("has no slots for no categories", () => {
    const band = bandScale([], [0, 100]);
    expect(band.step).toBe(0);
    expect(band.center("a")).toBeNull();
  });
});

describe("number ticks", () => {
  it("steps by 1, 2 or 5 times a power of ten", () => {
    expect(niceStep(10, 5)).toBe(2);
    expect(niceStep(100, 4)).toBe(50);
    expect(niceStep(1, 5)).toBe(0.2);
    expect(niceStep(7_00_000, 5)).toBe(2_00_000);
    expect(niceStep(0, 5)).toBe(1);
  });

  it("widens the range to whole steps and lists the ticks", () => {
    expect(niceTicks(3, 97, { count: 5 })).toEqual({ domain: [0, 100], ticks: [0, 20, 40, 60, 80, 100], step: 20 });
    expect(niceTicks(0.1, 0.7, { count: 3 }).ticks).toEqual([0, 0.2, 0.4, 0.6, 0.8]);
  });

  it("gives a flat range an axis from zero", () => {
    expect(niceTicks(1, 1, { count: 4, integer: true }).ticks).toEqual([0, 1]);
    expect(niceTicks(-3, -3, { count: 3 }).domain[1]).toBe(0);
    expect(niceTicks(0, 0).domain).toEqual([0, 1]);
  });

  it("never ticks between whole numbers for counts", () => {
    expect(niceTicks(0, 2, { count: 4, integer: true }).ticks).toEqual([0, 1, 2]);
  });

  it("includes zero for bars, and keeps whole steps only for whole values in a whole unit", () => {
    expect(valueTicks([142, 150], { zero: true }).domain[0]).toBe(0);
    expect(valueTicks([142, 150], { zero: false }).domain[0]).toBeGreaterThan(100);
    expect(valueTicks([0.02, 0.05], { zero: true, unit: "ratio" }).step).toBeLessThan(1);
    expect(valueTicks([1, 1], { zero: true, unit: "count" }).ticks).toEqual([0, 1]);
    expect(valueTicks([], { zero: true }).ticks).toEqual([0, 1]);
  });

  it("covers negative values", () => {
    const { domain } = valueTicks([-4, 6], { zero: true });
    expect(domain[0]).toBeLessThanOrEqual(-4);
    expect(domain[1]).toBeGreaterThanOrEqual(6);
  });
});

describe("time ticks", () => {
  it("ticks every month over a year of monthly data, no more than asked", () => {
    const ticks = timeTicks(at("2025-11-01"), at("2026-10-01"), "month", 6).map(iso);
    expect(ticks).toEqual(["2025-11-01", "2026-01-01", "2026-03-01", "2026-05-01", "2026-07-01", "2026-09-01"]);
  });

  it("ticks each month when there are few", () => {
    expect(timeTicks(at("2026-08-01"), at("2026-10-01"), "month", 6).map(iso)).toEqual(["2026-08-01", "2026-09-01", "2026-10-01"]);
  });

  it("ticks days for a short daily range, then weeks", () => {
    expect(timeTicks(at("2026-10-01"), at("2026-10-05"), "day", 6).map(iso)).toEqual(["2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04", "2026-10-05"]);
    const month = timeTicks(at("2026-10-01"), at("2026-10-31"), "day", 6);
    expect(month.length).toBeLessThanOrEqual(6);
    expect(iso(month[1]!)).toBe("2026-10-08");
  });

  it("ticks on firsts of months for a long daily range", () => {
    const ticks = timeTicks(at("2026-07-15"), at("2026-10-14"), "day", 4).map(iso);
    expect(ticks).toEqual(["2026-08-01", "2026-09-01", "2026-10-01"]);
  });

  it("has nothing to tick for a backwards or broken range", () => {
    expect(timeTicks(at("2026-10-01"), at("2026-09-01"), "month")).toEqual([]);
    expect(timeTicks(Number.NaN, at("2026-09-01"), "month")).toEqual([]);
  });
});
