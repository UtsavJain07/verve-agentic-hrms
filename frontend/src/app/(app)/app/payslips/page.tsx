import { Suspense } from "react";
import type { Metadata } from "next";

import { BankDetailsLink } from "@/components/payslips/bank-details-link";
import { PayslipsLoader } from "@/components/payslips/payslips-loader";

export const metadata: Metadata = {
  title: "Payslips",
};

/**
 * Payslips for everyone: your own, and someone else's for HR (and for an
 * admin with a reason). The heading is part of the prerendered page; the
 * way to your bank details waits for the session cookie, and the list loads
 * in the browser once the page has.
 */
export default function PayslipsPage() {
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Pay</p>
        <h1 className="text-3xl text-fg">Payslips</h1>
        <p className="max-w-prose text-md text-fg-muted">
          Each month&apos;s pay once its payroll is finalized: what was earned, what was deducted and why, and what reached the bank.
        </p>
        <Suspense fallback={null}>
          <BankDetailsLink />
        </Suspense>
      </header>
      <PayslipsLoader />
    </div>
  );
}
