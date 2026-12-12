import { describe, expect, it } from "vitest";

import { acceptSummary } from "@/lib/payroll/anomalies";
import { anomalyOf, bankChangeOf, payslipOf, payslipSummaryOf, preparersOf, runCardOf, runOf, summaryOf, totalsOf } from "@/lib/payroll/map";
import { coverageOf, monthChoice, openPeriods } from "@/lib/payroll/new-run";
import { financialYearCode } from "@/lib/payroll/period";
import { acceptBlockedReason, hasResults, idleText, stepNoteProblem, submitBlockedReason } from "@/lib/payroll/status";
import { ProblemError } from "@/lib/problem";

import { ANOMALIES, API_ANOMALIES, API_PAYSLIP_ITEMS, API_SUMMARY, MEERA, MEERA_REF, PAYSLIPS, ROHAN_REF, RUN_SUMMARY, apiBankChange, apiPayslip, apiRun, payslip } from "../../support/payroll";

function problem(slug: string, status: number): ProblemError {
  return new ProblemError({ type: `urn:verve:problem:${slug}`, title: slug, status });
}

describe("API answers as the payroll screens draw them", () => {
  it("turn a run into its card and its page", () => {
    const card = runCardOf(apiRun(), "22750000.00");
    expect(card).toEqual({
      id: "run-2026-10",
      period: "2026-10",
      status: "computed",
      employees: 240,
      net: "22750000.00",
      computedBy: MEERA,
      finalizedBy: null,
      progress: null,
    });
    const view = runOf(apiRun({ status: "in_review", submitted_by: ROHAN_REF, allowed_actions: ["reopen"] }));
    expect(view.submittedBy).toEqual({ id: ROHAN_REF.id, name: "Rohan Kulkarni" });
    expect(view.actions).toEqual(["reopen"]);
    expect(view.openAnomalies).toEqual({ high: 1, medium: 1, low: 1 });
    expect(view.version).toBe(4);
  });

  it("count people only once a compute has started, and show progress only while computing", () => {
    expect(runCardOf(apiRun({ status: "draft", computed_at: null, computed_by: null, people: 0 })).employees).toBeNull();
    const computing = runCardOf(apiRun({ status: "computing", progress_done: 100, progress_total: 240 }));
    expect(computing.progress).toEqual({ done: 100, total: 240 });
    expect(runCardOf(apiRun()).progress).toBeNull();
  });

  it("name who prepared a run, from the run or an approval's subject", () => {
    expect(preparersOf({ computed_by: MEERA_REF, submitted_by: null })).toEqual({ computedBy: MEERA, submittedBy: null });
  });

  it("turn a summary into totals, departments (with their colours when known) and lines", () => {
    expect(totalsOf(API_SUMMARY)).toEqual({
      employees: 240,
      ctc: "29750000.00",
      gross: "27650000.00",
      employer: "2100000.00",
      deductions: "4900000.00",
      net: "22750000.00",
      lopDays: "38.5",
    });
    const hues = new Map([
      ["dept-people", 5],
      ["dept-eng", 4],
      ["dept-sales", 2],
    ]);
    expect(summaryOf(API_SUMMARY, hues)).toEqual(RUN_SUMMARY);
    expect(summaryOf(API_SUMMARY).departments.map((row) => row.hue)).toEqual([null, null, null]);
  });

  it("turn anomalies into their views, with who accepted them by name", () => {
    expect(API_ANOMALIES.map(anomalyOf)).toEqual(ANOMALIES);
  });

  it("turn a payslip into its sheet, and a list item into its card", () => {
    expect(payslipOf(apiPayslip())).toEqual(payslip());
    expect(payslipOf(apiPayslip(payslip(), { structure_id: null, structure_name: "" })).person.structure).toBeNull();
    expect(API_PAYSLIP_ITEMS.map(payslipSummaryOf)).toEqual(PAYSLIPS);
  });

  it("turn a bank change into its view, with the account only masked", () => {
    expect(bankChangeOf(apiBankChange())).toEqual({ id: "change-1", version: 1, accountMasked: "XXXXXXXX4321", reason: "Moved to a new bank", status: "pending" });
  });
});

describe("a run's steps", () => {
  it("have results to show from Computed on", () => {
    expect(["draft", "computing"].map((status) => hasResults(status as "draft"))).toEqual([false, false]);
    expect(["computed", "in_review", "finalized", "paid"].every((status) => hasResults(status as "computed"))).toBe(true);
  });

  it("hold back submitting while a high anomaly is open, and say why", () => {
    expect(submitBlockedReason(0)).toBeNull();
    expect(submitBlockedReason(1)).toBe("1 high anomaly is still open: accept it with a note, or fix it and recompute, before submitting.");
    expect(submitBlockedReason(3)).toContain("3 high anomalies are still open");
  });

  it("take anomaly notes only while computed", () => {
    expect(acceptBlockedReason("computed")).toBeNull();
    expect(acceptBlockedReason("in_review")).toBe("The run is in review. Reopen it to accept more anomalies.");
    expect(acceptBlockedReason("paid")).toBe("The run is final: its anomalies stay as they were.");
    expect(acceptBlockedReason("draft")).toBe("Anomalies can be accepted once the run is computed.");
  });

  it("say what is going on when there is no step to take", () => {
    expect(idleText("computing")).toContain("Computing");
    expect(idleText("paid")).toBe("Paid. This run is closed.");
  });

  it("check the submit note (optional) and the reopen note (required)", () => {
    expect(stepNoteProblem("", false)).toBeNull();
    expect(stepNoteProblem("  ", true)).toBe("Say why the run is reopened. It goes on record with the withdrawn approval.");
    expect(stepNoteProblem("ok", false)).toBe("Write at least 3 characters, or leave the note out.");
    expect(stepNoteProblem("ok", true)).toBe("Write at least 3 characters.");
    expect(stepNoteProblem("Recheck the October joiners.", true)).toBeNull();
    expect(stepNoteProblem("x".repeat(501), false)).toBe("Keep the note to 500 characters.");
  });

  it("sum up accepting several anomalies, with why any were refused", () => {
    expect(acceptSummary({ succeeded: 3, failed: 0, results: [] })).toBe("Accepted 3 anomalies.");
    expect(
      acceptSummary({
        succeeded: 1,
        failed: 2,
        results: [
          { id: "a", status: 200, anomaly: API_ANOMALIES[0]!, problem_type: null, detail: null },
          { id: "b", status: 409, anomaly: null, problem_type: "urn:verve:problem:anomaly-not-open", detail: null },
          { id: "c", status: 412, anomaly: null, problem_type: "urn:verve:problem:precondition-failed", detail: null },
        ],
      }),
    ).toBe("Accepted 1 anomaly. 2 anomalies could not be accepted: This anomaly is already settled; This changed while you were looking.");
  });
});

describe("starting a run", () => {
  it("offers this month and the one before, in the company's time", () => {
    expect(openPeriods("2026-12-10")).toEqual(["2026-12", "2026-11"]);
    expect(openPeriods("2027-01-03")).toEqual(["2027-01", "2026-12"]);
  });

  it("names the financial year as the API does", () => {
    expect(financialYearCode("2026-12")).toBe("FY2026-27");
    expect(financialYearCode("2026-03")).toBe("FY2025-26");
  });

  it("reads rules coverage from the rules request", () => {
    expect(coverageOf({ isPending: true, isError: false, error: null })).toBe("checking");
    expect(coverageOf({ isPending: false, isError: false, error: null })).toBe("covered");
    expect(coverageOf({ isPending: false, isError: true, error: problem("not-found", 404) })).toBe("missing");
    expect(coverageOf({ isPending: false, isError: true, error: problem("internal", 500) })).toBe("unknown");
  });

  it("says why a month cannot be chosen: a run exists, or no rules cover it", () => {
    const runs = [{ id: "run-2026-11", period: "2026-11" }];
    expect(monthChoice("2026-11", runs, "covered")).toEqual({ period: "2026-11", existingId: "run-2026-11", reason: "November 2026 already has a run." });
    expect(monthChoice("2026-12", runs, "missing")).toEqual({
      period: "2026-12",
      existingId: null,
      reason: "No payroll rules cover the financial year 2026-27 yet.",
    });
    expect(monthChoice("2026-12", runs, "checking").reason).toBe("Checking the payroll rules…");
    expect(monthChoice("2026-12", runs, "covered").reason).toBeNull();
    // When the check itself failed, the API decides on send.
    expect(monthChoice("2026-12", runs, "unknown").reason).toBeNull();
  });
});
