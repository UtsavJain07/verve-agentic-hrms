import { describe, expect, it } from "vitest";

import { addMoney, formatRupees, shareOf, toAmount } from "@/lib/payroll/money";
import { financialYearOf, isPeriod, monthName, periodLabel, periodOf, periodShortLabel, previousPeriod } from "@/lib/payroll/period";
import { RUN_STATUS_LABELS, RUN_STEPS, actionLabel, isFinal, progressText } from "@/lib/payroll/status";

const NBSP = "\u00a0";

describe("rupees", () => {
  it("groups digits the Indian way and rounds to whole rupees", () => {
    expect(formatRupees("81234.50")).toBe("₹81,235");
    expect(formatRupees("22750000.00")).toBe("₹2,27,50,000");
    expect(formatRupees(0)).toBe("₹0");
  });

  it("keeps the paise when asked", () => {
    expect(formatRupees("81234.5", { paise: true })).toBe("₹81,234.50");
    expect(formatRupees("200", { paise: true })).toBe("₹200.00");
  });

  it("writes large amounts in lakh and crore for chart labels", () => {
    expect(formatRupees("4123456", { compact: true })).toBe(`₹41.2${NBSP}L`);
    expect(formatRupees("41234567", { compact: true })).toBe(`₹4.12${NBSP}Cr`);
    expect(formatRupees("99999", { compact: true })).toBe("₹99,999");
  });

  it("marks amounts below zero with a true minus sign, but never a rounded zero", () => {
    expect(formatRupees("-1500")).toBe("−₹1,500");
    expect(formatRupees("-0.2")).toBe("₹0");
  });

  it("shows text that is not a number as it is", () => {
    expect(formatRupees("pending")).toBe("pending");
    expect(toAmount("pending")).toBeNaN();
  });

  it("adds amounts exactly, in paise", () => {
    expect(addMoney("0.10", "0.20")).toBe("0.30");
    expect(addMoney("27650000.00", "2100000.00")).toBe("29750000.00");
    expect(addMoney()).toBe("0.00");
    expect(addMoney("1", "x")).toBe("NaN");
  });

  it("gives a part's share of a whole as a whole percentage", () => {
    expect(shareOf("22750000", "27650000")).toBe("82%");
    expect(shareOf(5, 0)).toBe("0%");
    expect(shareOf("x", 10)).toBe("0%");
  });
});

describe("payroll periods", () => {
  it("names a month in long and short form", () => {
    expect(periodLabel("2026-10")).toBe("October 2026");
    expect(periodShortLabel("2026-10")).toBe("Oct 2026");
    expect(monthName("2027-02")).toBe("February");
  });

  it("knows a period when it sees one", () => {
    expect(isPeriod("2026-10")).toBe(true);
    expect(isPeriod("2026-13")).toBe(false);
    expect(isPeriod("Oct 2026")).toBe(false);
    expect(periodLabel("soon")).toBe("soon");
  });

  it("steps back a month, across the turn of the year", () => {
    expect(previousPeriod("2026-10")).toBe("2026-09");
    expect(previousPeriod("2027-01")).toBe("2026-12");
    expect(periodOf("2026-10-14")).toBe("2026-10");
  });

  it("puts April to March in one financial year", () => {
    expect(financialYearOf("2026-04")).toBe("2026-27");
    expect(financialYearOf("2026-10")).toBe("2026-27");
    expect(financialYearOf("2027-03")).toBe("2026-27");
    expect(financialYearOf("2027-04")).toBe("2027-28");
    expect(financialYearOf("2099-12")).toBe("2099-00");
  });
});

describe("a run's states and actions", () => {
  it("lists the six states in order", () => {
    expect(RUN_STEPS.map((step) => step.label)).toEqual(["Draft", "Computing", "Computed", "In review", "Finalized", "Paid"]);
    expect(RUN_STATUS_LABELS.in_review).toBe("In review");
  });

  it("calls computing again a recompute", () => {
    expect(actionLabel("compute", "draft")).toBe("Compute");
    expect(actionLabel("compute", "computed")).toBe("Recompute");
    expect(actionLabel("submit_review", "computed")).toBe("Submit for review");
    expect(actionLabel("mark_paid", "finalized")).toBe("Mark paid");
  });

  it("treats finalized and paid runs as final", () => {
    expect(isFinal("finalized")).toBe(true);
    expect(isFinal("paid")).toBe(true);
    expect(isFinal("in_review")).toBe(false);
  });

  it("says how far a compute has got", () => {
    expect(progressText(340, 1000)).toBe("340 of 1,000 people");
    expect(progressText(0, 1)).toBe("0 of 1 person");
  });
});
