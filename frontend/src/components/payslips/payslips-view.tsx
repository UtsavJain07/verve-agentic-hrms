"use client";

import { Suspense } from "react";

import { QueryProvider } from "@/components/providers/query-provider";

import { Payslips } from "./payslips";
import { PayslipsSkeleton } from "./payslips-skeleton";

/** The payslips page with its query cache. */
export default function PayslipsView() {
  return (
    <QueryProvider>
      <Suspense fallback={<PayslipsSkeleton />}>
        <Payslips />
      </Suspense>
    </QueryProvider>
  );
}
