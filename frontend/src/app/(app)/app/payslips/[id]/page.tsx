import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { PayslipLoader } from "@/components/payslips/payslip-loader";

export const metadata: Metadata = {
  title: "Payslip",
};

/**
 * One payslip. The heading and the way back to your payslips are part of
 * the prerendered page (and stay off paper: the sheet carries its own
 * heading); the payslip loads in the browser once the page has.
 */
export default function PayslipPage() {
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-8 print:max-w-none print:gap-0">
      <header className="flex flex-col gap-3 print:hidden">
        <Link href="/app/payslips" className="inline-flex w-fit items-center gap-1.5 text-sm text-fg-muted hover:text-fg">
          <ArrowLeft aria-hidden className="size-4" />
          Your payslips
        </Link>
        <p className="eyebrow enter-rise">Pay</p>
        <h1 className="text-3xl text-fg">Payslip</h1>
      </header>
      <PayslipLoader />
    </div>
  );
}
