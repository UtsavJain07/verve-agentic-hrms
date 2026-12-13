import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { PAYSLIP_FOOTER, PayslipSheet } from "@/components/payslips/payslip-sheet";
import { TaxExplainer } from "@/components/payslips/tax-explainer";
import { daysSentence, grossParts, linesOf, summaryParts, totalOf } from "@/lib/payroll/payslip";
import { REBATE_RULE, TAX_BASIS, monthSentence, monthShare, taxSums } from "@/lib/payroll/tax";

import { PAYSLIPS, PAYSLIP_LINES, TAX, juniorPayslip, payslip } from "../../support/payroll";

describe("a payslip arranged for reading", () => {
  it("splits gross pay into net pay and each deduction, in chart order", () => {
    expect(grossParts(payslip()).map((part) => `${part.id}:${part.role}`)).toEqual(["net:net", "TDS:tax", "PF_EE:pf", "PT:pt"]);
    expect(summaryParts(PAYSLIPS[0]!).map((part) => part.id)).toEqual(["net", "deductions"]);
  });

  it("keeps each side's lines in the payslip's order, and adds them exactly", () => {
    expect(linesOf(PAYSLIP_LINES, "deduction").map((line) => line.code)).toEqual(["PF_EE", "PT", "TDS"]);
    expect(totalOf(linesOf(PAYSLIP_LINES, "earning"))).toBe("110141.00");
  });

  it("puts the month's days in a sentence", () => {
    expect(daysSentence(payslip())).toBe("Paid for 20.5 of 22 working days, after 1.5 days of loss of pay.");
    expect(daysSentence(payslip({ lopDays: "0.0", paidDays: "22.0" }))).toBe("Paid for 22 of 22 working days.");
    expect(daysSentence(payslip({ eligibleDays: "12.0", lopDays: "1.0", paidDays: "11.0" }))).toBe(
      "Employed for 12 days of the month's 22 working days; paid for 11 days, after 1 day of loss of pay.",
    );
  });
});

describe("income tax in plain words", () => {
  it("works out taxable income, then the tax, leaving out reliefs that do not apply", () => {
    const [income, tax] = taxSums(TAX, "2026-27");
    expect(income!.title).toBe("Your income for 2026-27");
    expect(income!.lines.map((line) => `${line.sign ?? ""}${line.label}`)).toEqual([
      "Projected income: paid so far, and the months left at this month's pay",
      "minusStandard deduction",
      "Taxable income",
    ]);
    expect(tax!.lines.map((line) => line.id)).toEqual(["slabs", "cess", "annual"]);
    const withRelief = taxSums({ ...TAX, rebate: "60000.00", marginalRelief: "1200.00", surcharge: "500.00" }, "2026-27")[1]!;
    expect(withRelief.lines.map((line) => line.id)).toEqual(["slabs", "rebate", "relief", "surcharge", "cess", "annual"]);
    expect(withRelief.lines[1]!.label).toBe("Rebate under section 156");
  });

  it("spreads what is left over the months left", () => {
    expect(monthShare(TAX)).toEqual({ left: "46150.00", share: "7691.67", capped: false });
    expect(monthSentence(TAX)).toBe(
      "₹46,150 was deducted in earlier months, so ₹46,150 is left to deduct over the 6 months left in the year, this one included: ₹7,692 a month.",
    );
  });

  it("says when this month was capped to keep net pay above zero", () => {
    const capped = { ...TAX, tds: "2000.00" };
    expect(monthShare(capped).capped).toBe(true);
    expect(monthSentence(capped)).toContain("This month takes ₹2,000, capped so your net pay stays above zero");
  });

  it("says when no tax is due", () => {
    expect(monthSentence({ ...TAX, annualTax: "0.00", rebate: "25000.00" })).toBe(
      "The rebate under section 156 covers all the tax on your projected income, so no income tax is deducted this year.",
    );
    expect(monthSentence({ ...TAX, annualTax: "0.00" })).toBe("No income tax is due on your projected income, so none is deducted.");
  });

  it("shows the sums and this month's share", () => {
    render(<TaxExplainer tax={TAX} fy="2026-27" />);
    const taxable = screen.getByRole("table", { name: "Your income for 2026-27" });
    expect(within(taxable).getByRole("row", { name: /Standard deduction/ }).textContent).toBe("−less Standard deduction₹75,000");
    expect(screen.getByTestId("tax-month").textContent).toContain("This month: ₹7,692.");
  });

  it("names the sections of the Income-tax Act, 2025 that it follows", () => {
    expect(TAX_BASIS).toBe(
      "Worked out under the new tax regime of the Income-tax Act, 2025 (section 202), and deducted from salary under section 392 at the average rate for the year: each month takes a share of what the whole year will owe.",
    );
    expect(REBATE_RULE).toBe(
      "Under section 156 there is no tax on taxable income up to ₹12 lakh; just above it, marginal relief caps the tax at the income over ₹12 lakh.",
    );
    render(<TaxExplainer tax={TAX} fy="2026-27" />);
    expect(screen.getByTestId("tax-basis").textContent).toBe(TAX_BASIS);
    expect(screen.getByTestId("tax-rebate-rule").textContent).toBe(REBATE_RULE);
  });

  it("says when a payslip has no projection", () => {
    render(<TaxExplainer tax={null} fy="2026-27" />);
    expect(screen.getByText("This payslip has no income tax projection.")).toBeTruthy();
    expect(screen.queryByTestId("tax-basis")).toBeNull();
  });
});

describe("PayslipSheet", () => {
  it("shows the person as they were, the days, every line and the rules it was computed under", () => {
    render(<PayslipSheet payslip={payslip()} />);
    const sheet = screen.getByTestId("payslip");
    expect(sheet.hasAttribute("data-payslip-sheet")).toBe(true);
    expect(screen.getByRole("heading", { name: "October 2026" })).toBeTruthy();
    expect(within(screen.getByTestId("payslip-person")).getByText("XXXXXXXX4321")).toBeTruthy();
    expect(screen.getByTestId("payslip-net").textContent).toBe("₹1,00,449.00");
    expect(screen.getByTestId("payslip-days").textContent).toBe("Paid for 20.5 of 22 working days, after 1.5 days of loss of pay.");

    const earnings = screen.getByRole("table", { name: "Earnings" });
    expect(within(earnings).getAllByRole("row").map((row) => row.textContent)).toEqual([
      "LineAmount",
      "Basic₹55,909.00",
      "House rent allowance₹22,364.00",
      "Special allowance₹31,868.00",
      "Gross pay₹1,10,141.00",
    ]);
    const deductions = screen.getByRole("table", { name: "Deductions" });
    expect(within(deductions).getByRole("row", { name: /Total deductions/ }).textContent).toBe("Total deductions₹9,692.00");
    expect(within(screen.getByRole("table", { name: "Paid by the company on top" })).getByText("Employer provident fund")).toBeTruthy();

    const footer = screen.getByTestId("payslip-footer");
    expect(footer.textContent).toContain("Worked out under payroll rules FY2026-27+3f9a1c2b7d4e.");
    expect(footer.textContent).toContain(PAYSLIP_FOOTER);
    expect(PAYSLIP_FOOTER).toBe("Simplified and illustrative; not tax advice.");
  });

  it("prints on A4 without the workspace or any motion", () => {
    const print = vi.spyOn(window, "print").mockImplementation(() => {});
    const { container } = render(<PayslipSheet payslip={payslip()} />);
    fireEvent.click(screen.getByRole("button", { name: "Print" }));
    expect(print).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Print" }).className).toContain("print:hidden");
    const css = container.querySelector("style")!.textContent!;
    expect(css).toContain("size: A4");
    expect(css).toContain("color-scheme: light");
    expect(css).toContain("animation: none !important");
  });

  it("shows a junior's ESI lines on both sides, and no professional tax in Haryana", () => {
    const slip = juniorPayslip();
    expect(grossParts(slip).map((part) => `${part.id}:${part.role}`)).toEqual(["net:net", "PF_EE:pf", "ESI_EE:esi"]);
    render(<PayslipSheet payslip={slip} />);
    expect(within(screen.getByTestId("payslip-person")).getByText("Gurugram (HR)")).toBeTruthy();
    const deductions = screen.getByRole("table", { name: "Deductions" });
    expect(within(deductions).getAllByRole("row").map((row) => row.textContent)).toEqual([
      "LineAmount",
      "Provident fund₹1,200.00",
      "Employee State Insurance₹141.00",
      "Total deductions₹1,341.00",
    ]);
    const employer = screen.getByRole("table", { name: "Paid by the company on top" });
    expect(within(employer).getAllByRole("row").map((row) => row.textContent)).toEqual([
      "LineAmount",
      "Employer provident fund₹1,200.00",
      "Employer State Insurance₹611.00",
      "Employer contributions₹1,811.00",
    ]);
    expect(screen.getByText("The company pays these on top of your gross pay; nothing is taken from your pay for them.")).toBeTruthy();
    expect(screen.getByTestId("tax-month").textContent).toBe("No income tax is due on your projected income, so none is deducted. This month: ₹0.");
  });

  it("says so when a detail was not on record", () => {
    render(<PayslipSheet payslip={payslip({ person: { ...payslip().person, panMasked: null, structure: null } })} />);
    expect(within(screen.getByTestId("payslip-person")).getAllByText("Not on record")).toHaveLength(2);
  });
});
