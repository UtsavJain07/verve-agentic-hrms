"use client";

import { useQuery } from "@tanstack/react-query";

import FinalizeDialog from "@/components/payroll/finalize-dialog";
import { useViewer } from "@/components/session/viewer-provider";
import { anomalyOf, preparersOf, totalsOf } from "@/lib/payroll/map";
import { anomaliesOptions, summaryOptions } from "@/lib/payroll/queries";
import { can } from "@/lib/session/viewer";

import type { PayrollApproval } from "./payroll-card-brief";

interface FinalizeFromInboxProps {
  approval: PayrollApproval;
  pending: boolean;
  done: boolean;
  failure: string | null;
  onConfirm: () => void;
  onClose: () => void;
}

/**
 * The finalize dialog for a payroll card: approving a run in the inbox
 * finalizes it, so the same dialog states the four-eyes rule, shows the
 * totals and what is still open, and asks for the month to be typed.
 * Loaded when A or Approve is first pressed on a payroll card.
 */
export default function FinalizeFromInbox({ approval, pending, done, failure, onConfirm, onClose }: FinalizeFromInboxProps) {
  const viewer = useViewer();
  const runsPayroll = can(viewer, "payroll.run");
  const runId = approval.subject_id;
  const summary = useQuery({ ...summaryOptions(runId), enabled: runsPayroll });
  const anomalies = useQuery({ ...anomaliesOptions(runId, { status: "open" }), enabled: runsPayroll });
  return (
    <FinalizeDialog
      period={approval.payroll_run.period}
      preparers={preparersOf(approval.payroll_run)}
      viewerId={viewer.userId}
      totals={summary.data ? totalsOf(summary.data) : null}
      anomalies={anomalies.data ? anomalies.data.map(anomalyOf) : null}
      pending={pending}
      done={done}
      failure={failure}
      onConfirm={onConfirm}
      onClose={onClose}
    />
  );
}
