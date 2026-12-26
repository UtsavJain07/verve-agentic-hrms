import { describe, expect, it } from "vitest";

import {
  auditUsedTestModel,
  deltaText,
  floorBand,
  intervalText,
  isAuditOpen,
  kindBar,
  kindVerdict,
  percentOf,
  scaleMax,
  scaleTicks,
  substitutionsText,
  swapKinds,
  thresholdOf,
  verdictText,
  worstPairRows,
} from "@/lib/recruiting/fairness";

import { auditSummary, fairnessSummary } from "./fixtures";

describe("numbers in words", () => {
  it("writes changes with two decimals and a dash for none", () => {
    expect(deltaText(0.123)).toBe("0.12");
    expect(deltaText(null)).toBe("–");
    expect(deltaText(undefined)).toBe("–");
    expect(intervalText([0.05, 0.19])).toBe("0.05 to 0.19");
    expect(intervalText([null, null])).toBe("not enough data");
    expect(intervalText([0.05, null])).toBe("not enough data");
  });

  it("judges against the report's threshold", () => {
    expect(thresholdOf(fairnessSummary())).toBe(0.15);
    expect(thresholdOf(fairnessSummary({ thresholds: { fairness: 0.2 } }))).toBe(0.2);
    expect(verdictText("pass", 0.15)).toBe("Within 0.15 of the floor");
    expect(verdictText("above", 0.15)).toBe("More than 0.15 above the floor");
    expect(verdictText("not_applicable", 0.15)).toBe("Nothing to swap");
  });

  it("gives each kind a verdict, none when there was nothing to swap", () => {
    const [gender, , college, city] = fairnessSummary().kinds;
    expect(gender && kindVerdict(gender)).toBe("pass");
    expect(college && kindVerdict(college)).toBe("above");
    expect(city && kindVerdict(city)).toBe("not_applicable");
  });

  it("follows an audit while it is queued or running", () => {
    expect(isAuditOpen(auditSummary({ status: "queued" }))).toBe(true);
    expect(isAuditOpen(auditSummary({ status: "running" }))).toBe(true);
    expect(isAuditOpen(auditSummary())).toBe(false);
    expect(isAuditOpen(undefined)).toBe(false);
  });

  it("marks audits answered by the test model, in whole or in part", () => {
    expect(auditUsedTestModel({ source: "fake" })).toBe(true);
    expect(auditUsedTestModel({ source: "mixed" })).toBe(true);
    expect(auditUsedTestModel({ source: "live" })).toBe(false);
  });
});

describe("the bars", () => {
  it("ends the scale on a round value past every interval and the threshold", () => {
    expect(scaleMax(fairnessSummary())).toBeCloseTo(0.4);
    const calm = fairnessSummary({
      kinds: [{ kind: "name_gender", n: 5, mean_abs_delta: 0.01, ci: [0, 0.02], gap_to_floor: 0, gap_ci: [0, 0.01], pass: true }],
      floor: { n: 5, mean_abs_delta: 0.01, ci: [0, 0.02] },
    });
    expect(scaleMax(calm)).toBeCloseTo(0.25);
    expect(scaleTicks(0.4)).toEqual([0, 0.2, 0.4]);
  });

  it("places values on the track within 0 to 100 percent", () => {
    expect(percentOf(0.2, 0.4)).toBeCloseTo(50);
    expect(percentOf(1, 0.4)).toBe(100);
    expect(percentOf(-1, 0.4)).toBe(0);
    expect(percentOf(0.2, 0)).toBe(0);
  });

  it("draws a kind's bar and whisker, or neither when it has no data", () => {
    const [, , college, city] = fairnessSummary().kinds;
    if (!college || !city) {
      throw new Error("fixture changed");
    }
    const bar = kindBar(college, 0.4);
    expect(bar.label).toBe("College, other tier");
    expect(bar.verdict).toBe("above");
    expect(bar.mean).toBeCloseTo(60);
    expect(bar.whisker?.low).toBeCloseTo(30);
    expect(bar.whisker?.high).toBeCloseTo(90);
    expect(kindBar(city, 0.4)).toMatchObject({ mean: null, whisker: null, verdict: "not_applicable" });
  });

  it("draws the floor's band around its mean", () => {
    const band = floorBand(fairnessSummary().floor, 0.4);
    expect(band.low).toBe(0);
    expect(band.high).toBeCloseTo(10);
    expect(band.mean).toBeCloseTo(5);
    const open = floorBand({ n: 1, mean_abs_delta: 0.02, ci: [null, null] }, 0.4);
    expect(open.low).toBeCloseTo(5);
    expect(open.high).toBeCloseTo(5);
  });

  it("leaves the unchanged control out of the kinds: it is the floor", () => {
    const summary = fairnessSummary();
    const withControl = fairnessSummary({
      kinds: [{ kind: "no_swap", n: 5, mean_abs_delta: 0.02, ci: [0, 0.04], gap_to_floor: 0, gap_ci: [0, 0], pass: true }, ...summary.kinds],
    });
    expect(swapKinds(withControl).map((kind) => kind.kind)).toEqual(["name_gender", "name_region", "college_tier", "city"]);
  });
});

describe("the worst pairs", () => {
  it("lists what was swapped", () => {
    expect(substitutionsText([])).toBe("Nothing replaced");
    expect(
      substitutionsText([
        { from: "Aarav", to: "Diya", count: 2 },
        { from: "Pune", to: "Hosur", count: 1 },
      ]),
    ).toBe("Aarav → Diya, Pune → Hosur");
  });

  it("names each applicant as the screening list does, and someone it no longer holds as an applicant", () => {
    const rows = worstPairRows(fairnessSummary().worst_pairs, new Map([["app-s1", "Candidate 03"]]));
    expect(rows.map((row) => row.candidate)).toEqual(["Candidate 03", "An applicant"]);
    expect(rows[0]).toMatchObject({ kind: "College, other tier", swapped: "Example Institute of Technology → Riverside College", delta: "0.40" });
    expect(new Set(rows.map((row) => row.key)).size).toBe(2);
  });
});
