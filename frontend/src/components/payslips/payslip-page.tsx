"use client";

import { useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Lock, PencilRuler, ShieldAlert } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { useViewer } from "@/components/session/viewer-provider";
import { Button } from "@/components/ui/button";
import { problemStatus } from "@/lib/api/request";
import type { Payslip } from "@/lib/api/types";
import { redirectToSignIn } from "@/lib/auth/sign-in-redirect";
import { payslipOf } from "@/lib/payroll/map";
import { payrollFailureText } from "@/lib/payroll/problems";
import { payslipOptions, readPayslipWithReason } from "@/lib/payroll/queries";
import { isFinal } from "@/lib/payroll/status";
import { firstNameOf } from "@/lib/people/names";
import type { Viewer } from "@/lib/session/viewer";

import { BreakGlassPrompt } from "./break-glass-prompt";
import { PayslipSheet } from "./payslip-sheet";
import { PayslipSkeleton } from "./payslip-skeleton";

/**
 * One payslip: your own, any for HR, and for an admin after giving a reason
 * (the API refuses the plain read, and the reason is asked for here). A
 * payslip of a run not yet finalized is marked as a draft that can change.
 */
export function PayslipPage({ id }: { id: string }) {
  const viewer = useViewer();
  const payslip = useQuery(payslipOptions(id));
  const [read, setRead] = useState<Payslip | null>(null);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  async function readWithReason(reason: string) {
    setPending(true);
    setFailure(null);
    try {
      setRead(await readPayslipWithReason(id, reason));
    } catch (error) {
      if (problemStatus(error) === 401) {
        redirectToSignIn();
      }
      setFailure(payrollFailureText(error));
    } finally {
      setPending(false);
    }
  }

  if (read) {
    return (
      <div className="flex flex-col gap-4">
        <p role="status" className="flex items-start gap-2.5 rounded-tile border border-marigold/45 bg-marigold/10 px-3 py-2.5 text-md text-fg print:hidden">
          <ShieldAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
          This read was recorded in the audit log with your reason.
        </p>
        <Sheet payslip={read} viewer={viewer} />
      </div>
    );
  }
  if (payslip.isPending) {
    return <PayslipSkeleton />;
  }
  if (payslip.isError) {
    const status = problemStatus(payslip.error);
    if (status === 403 && viewer.role === "admin") {
      return (
        <BreakGlassPrompt
          intro="This payslip is private to its person and HR."
          submitLabel="Read the payslip and record why"
          pending={pending}
          failure={failure}
          onSubmit={(reason) => void readWithReason(reason)}
        />
      );
    }
    if (status === 403) {
      return (
        <p
          className="flex items-start gap-2.5 rounded-tile border border-grout-strong bg-surface-1 px-4 py-3 text-md text-fg-muted"
          data-testid="payslip-private"
        >
          <Lock aria-hidden className="mt-0.5 size-4 shrink-0" />
          This payslip is private: only its person and HR can read it.
        </p>
      );
    }
    if (status === 404 || status === 422) {
      return <NoSuchPayslip />;
    }
    return <InlineProblem error={payslip.error} onRetry={() => void payslip.refetch()} />;
  }
  return <Sheet payslip={payslip.data} viewer={viewer} />;
}

/**
 * The sheet with, for a run still open, the draft mark. Someone else's
 * payslip also leads to that person's list; the way back to your own is in
 * the page's header.
 */
function Sheet({ payslip, viewer }: { payslip: Payslip; viewer: Viewer }) {
  const own = payslip.employee_id === viewer.employee?.id;
  return (
    <div className="flex flex-col gap-6">
      {!own && (
        <Link
          href={`/app/payslips?employee=${payslip.employee_id}`}
          className="inline-flex w-fit items-center gap-1.5 text-sm text-fg-muted hover:text-fg print:hidden"
        >
          <ArrowLeft aria-hidden className="size-4" />
          All of {firstNameOf(payslip.employee_name)}&apos;s payslips
        </Link>
      )}
      {!isFinal(payslip.run_status) && (
        <p className="flex items-start gap-2.5 rounded-tile border border-marigold/45 bg-marigold/10 px-3 py-2.5 text-md text-fg" data-testid="payslip-draft">
          <PencilRuler aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
          A draft: its run is not finalized yet, so this payslip can still change.
        </p>
      )}
      <PayslipSheet payslip={payslipOf(payslip)} />
    </div>
  );
}

function NoSuchPayslip() {
  return (
    <div className="flex flex-col items-start gap-4" data-testid="payslip-missing">
      <h2 className="text-2xl text-fg">There is no such payslip</h2>
      <p className="max-w-prose text-md text-fg-muted">
        This link does not lead to a payslip. Check that it was copied in full, or pick the month from the list.
      </p>
      <Button asChild variant="secondary">
        <Link href="/app/payslips">
          <ArrowLeft aria-hidden />
          All payslips
        </Link>
      </Button>
    </div>
  );
}
