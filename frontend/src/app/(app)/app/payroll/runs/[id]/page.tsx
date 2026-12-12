import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { RunLoader } from "@/components/payroll/run-loader";

export const metadata: Metadata = {
  title: "Payroll run",
};

/**
 * One payroll run, for HR. The heading is part of the prerendered page; the
 * run itself (live while it computes) loads in the browser once the page has,
 * and checks the viewer's role there.
 */
export default function PayrollRunPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <Link href="/app/payroll" className="inline-flex w-fit items-center gap-1.5 text-sm text-fg-muted hover:text-fg">
          <ArrowLeft aria-hidden className="size-4" />
          All runs
        </Link>
        <p className="eyebrow enter-rise">Payroll</p>
        <h1 className="text-3xl text-fg">Payroll run</h1>
      </header>
      <RunLoader />
    </div>
  );
}
