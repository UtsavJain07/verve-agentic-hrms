import type { Metadata } from "next";

import { PayrollLoader } from "@/components/payroll/payroll-loader";

export const metadata: Metadata = {
  title: "Payroll",
};

/**
 * Payroll runs, for HR. The heading is part of the prerendered page; the
 * runs load in the browser once the page has, and the list checks the
 * viewer's role there.
 */
export default function PayrollPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Pay</p>
        <h1 className="text-3xl text-fg">Payroll</h1>
        <p className="max-w-prose text-md text-fg-muted">
          One run a month: compute it, look over its anomalies, submit it for review, and a second HR user finalizes it and releases the payslips.
        </p>
      </header>
      <PayrollLoader />
    </div>
  );
}
