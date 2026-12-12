"use client";

import { Suspense } from "react";
import { useQuery } from "@tanstack/react-query";

import { useViewer } from "@/components/session/viewer-provider";
import { Skeleton } from "@/components/ui/skeleton";
import type { Approval, PayrollRunSubject } from "@/lib/api/types";
import { payrollRunSubjectOf } from "@/lib/approvals/subjects";
import { totalsOf } from "@/lib/payroll/map";
import { summaryOptions } from "@/lib/payroll/queries";
import type { RunTotals } from "@/lib/payroll/views";
import { can } from "@/lib/session/viewer";

import { PayrollRunBrief } from "./payroll-run-brief";

export type PayrollApproval = Approval & { payroll_run: PayrollRunSubject };

/**
 * A payroll approval's brief on its card. The approval carries no money
 * (admins can list approvals), so the totals come from the run's summary,
 * read when the card opens and only for viewers who run payroll.
 */
export function PayrollCardBrief({ approval }: { approval: PayrollApproval }) {
  return (
    <Suspense fallback={<Skeleton className="h-56" />}>
      <Brief approval={approval} />
    </Suspense>
  );
}

function Brief({ approval }: { approval: PayrollApproval }) {
  const runsPayroll = can(useViewer(), "payroll.run");
  const summary = useQuery({ ...summaryOptions(approval.subject_id), enabled: runsPayroll });
  let totals: RunTotals | "loading" | null = null;
  if (runsPayroll && summary.isPending) {
    totals = "loading";
  } else if (summary.data) {
    totals = totalsOf(summary.data);
  }
  return <PayrollRunBrief subject={payrollRunSubjectOf(approval)} totals={totals} />;
}
