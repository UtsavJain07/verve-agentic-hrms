import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { BankChangeBrief } from "@/components/approvals/bank-change-brief";
import { PayrollRunBrief } from "@/components/approvals/payroll-run-brief";
import { bankChangeSubject, openAnomaliesText, payrollRunSubject, preparedBy, type PayrollRunSubjectView } from "@/lib/approvals/subjects";

import { RUN_TOTALS } from "../../support/payroll";

const SUBJECT: PayrollRunSubjectView = {
  runId: "run-2026-10",
  period: "2026-10",
  employees: 240,
  computedBy: "Meera Iyer",
  submittedBy: "Meera Iyer",
  openAnomalies: { high: 0, medium: 1, low: 2 },
};

describe("payroll approvals in words", () => {
  it("name the month or the new account", () => {
    expect(payrollRunSubject(SUBJECT)).toBe("Payroll for October 2026");
    expect(bankChangeSubject({ accountMasked: "XXXXXXXX4321" })).toBe("New bank account XXXXXXXX4321");
  });

  it("say who prepared the run", () => {
    expect(preparedBy(SUBJECT)).toBe("Meera Iyer computed and submitted it");
    expect(preparedBy({ computedBy: "Meera Iyer", submittedBy: "Rohan Kulkarni" })).toBe("Meera Iyer computed it; Rohan Kulkarni submitted it");
    expect(preparedBy({ computedBy: null, submittedBy: "Rohan Kulkarni" })).toBe("Rohan Kulkarni submitted it");
    expect(preparedBy({ computedBy: null, submittedBy: null })).toBe("Prepared by HR");
  });

  it("count what is still open", () => {
    expect(openAnomaliesText(SUBJECT.openAnomalies)).toBe("3 open: 1 medium and 2 low");
    expect(openAnomaliesText({ high: 0, medium: 0, low: 0 })).toBe("None open");
  });
});

describe("PayrollRunBrief", () => {
  it("shows the people, who prepared it, what is open and a link to the run", () => {
    render(<PayrollRunBrief subject={SUBJECT} totals={null} />);
    const brief = screen.getByTestId("payroll-run-brief");
    expect(within(brief).getByText("240")).toBeTruthy();
    expect(within(brief).getByText("Meera Iyer computed and submitted it")).toBeTruthy();
    expect(within(screen.getByTestId("payroll-open-anomalies")).getAllByText(/medium|low/).map((chip) => chip.textContent)).toEqual(["1 medium", "2 low"]);
    expect(within(brief).getByRole("link", { name: "Open the run" }).getAttribute("href")).toBe("/app/payroll/runs/run-2026-10");
    expect(within(brief).getByText(/Approving opens the finalize dialog/)).toBeTruthy();
    expect(screen.queryByTestId("run-totals")).toBeNull();
  });

  it("shows HR the totals once they load", () => {
    const { rerender } = render(<PayrollRunBrief subject={SUBJECT} totals="loading" />);
    expect(screen.queryByTestId("run-totals")).toBeNull();
    rerender(<PayrollRunBrief subject={SUBJECT} totals={RUN_TOTALS} />);
    expect(within(screen.getByTestId("run-totals")).getByText("₹2,27,50,000")).toBeTruthy();
  });

  it("says when nothing is open", () => {
    render(<PayrollRunBrief subject={{ ...SUBJECT, openAnomalies: { high: 0, medium: 0, low: 0 } }} totals={null} />);
    expect(screen.getByTestId("payroll-open-anomalies").textContent).toBe("None");
  });
});

describe("BankChangeBrief", () => {
  it("shows the new account masked and what approving does", () => {
    render(<BankChangeBrief subject={{ accountMasked: "XXXXXXXX4321", reason: "Moved banks" }} firstName="Priya" />);
    const brief = screen.getByTestId("bank-change-brief");
    expect(within(brief).getByText("XXXXXXXX4321")).toBeTruthy();
    expect(brief.textContent).toContain("Approving sends Priya's pay to this account from the next payroll run.");
  });
});
