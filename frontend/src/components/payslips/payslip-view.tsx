"use client";

import { Suspense } from "react";
import { useParams } from "next/navigation";

import { QueryProvider } from "@/components/providers/query-provider";

import { PayslipPage } from "./payslip-page";
import { PayslipSkeleton } from "./payslip-skeleton";

/** The payslip named in the address, with its query cache. */
export default function PayslipView() {
  const { id } = useParams<{ id: string }>();
  return (
    <QueryProvider>
      <Suspense fallback={<PayslipSkeleton />}>
        <PayslipPage id={id} />
      </Suspense>
    </QueryProvider>
  );
}
