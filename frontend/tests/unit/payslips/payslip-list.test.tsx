import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PayslipList } from "@/components/payslips/payslip-list";

import { PAYSLIPS, payslip } from "../../support/payroll";

describe("PayslipList", () => {
  it("shows the latest as a donut of where its gross pay went, from its lines once loaded", () => {
    const { container, rerender } = render(<PayslipList items={PAYSLIPS} latest={null} />);
    const latest = screen.getByTestId("latest-payslip");
    expect(within(latest).getByRole("heading", { name: "October 2026" })).toBeTruthy();
    expect(within(latest).getByRole("link", { name: "Open payslip" }).getAttribute("href")).toBe("/app/payslips/slip-2026-10");
    expect([...container.querySelectorAll("circle[data-part]")].map((circle) => circle.getAttribute("data-part"))).toEqual(["net", "deductions"]);

    rerender(<PayslipList items={PAYSLIPS} latest={payslip()} />);
    expect([...container.querySelectorAll("circle[data-part]")].map((circle) => circle.getAttribute("data-part"))).toEqual(["net", "TDS", "PF_EE", "PT"]);
  });

  it("ignores a loaded payslip that is not the latest", () => {
    const { container } = render(<PayslipList items={PAYSLIPS} latest={payslip({ id: "slip-old" })} />);
    expect(container.querySelectorAll("circle[data-part]")).toHaveLength(2);
  });

  it("gives each month a card with its net pay and share of gross, by financial year", () => {
    render(<PayslipList items={PAYSLIPS} latest={null} />);
    expect(screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent)).toEqual([
      "October 2026",
      "Financial year 2026-27",
      "Financial year 2025-26",
    ]);
    const cards = screen.getAllByTestId("payslip-card");
    expect(cards.map((card) => card.dataset.period)).toEqual(["2026-10", "2026-09", "2026-03"]);
    expect(cards[0]!.getAttribute("href")).toBe("/app/payslips/slip-2026-10");
    expect(cards[0]!.textContent).toBe("Oct 2026Net pay₹1,00,44991% of ₹1,10,141 gross; ₹9,692 deducted");
  });

  it("opens payslips where the page says", () => {
    render(<PayslipList items={PAYSLIPS} latest={null} hrefOf={(item) => `/app/payslips/${item.id}?employee=emp-priya`} />);
    expect(screen.getAllByTestId("payslip-card")[1]!.getAttribute("href")).toBe("/app/payslips/slip-2026-09?employee=emp-priya");
  });

  it("says when there are none yet", () => {
    render(<PayslipList items={[]} latest={null} />);
    expect(screen.getByText("No payslips yet")).toBeTruthy();
  });
});
