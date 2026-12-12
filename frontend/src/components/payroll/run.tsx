"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Calculator, CircleAlert } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { useViewer } from "@/components/session/viewer-provider";
import { Button } from "@/components/ui/button";
import { problemStatus } from "@/lib/api/request";
import { runOf } from "@/lib/payroll/map";
import { runOptions } from "@/lib/payroll/queries";
import { hasResults } from "@/lib/payroll/status";
import type { RunView } from "@/lib/payroll/views";

import { RunActions } from "./run-actions";
import { RunAnomalies } from "./run-anomalies";
import { RunHeader } from "./run-header";
import { RunPayslips } from "./run-payslips";
import { RunResults } from "./run-results";
import { RunSkeleton } from "./run-skeleton";

/**
 * One run: where it stands and what can be done next, then (once computed)
 * what it pays, its anomalies and its payslips. While it computes, the live
 * connection refetches it on every progress report, so the stepper moves
 * on without a reload.
 */
export function Run({ id }: { id: string }) {
  const viewer = useViewer();
  const run = useQuery(runOptions(id));

  if (run.isPending) {
    return <RunSkeleton />;
  }
  if (run.isError) {
    const status = problemStatus(run.error);
    return status === 404 || status === 422 ? <NoSuchRun /> : <InlineProblem error={run.error} onRetry={() => void run.refetch()} />;
  }

  const view = runOf(run.data);
  return (
    <div className="flex flex-col gap-10" data-testid="payroll-run" data-run-id={view.id} data-status={view.status}>
      <div className="flex flex-col gap-4">
        <RunHeader run={view} fy={run.data.fy} />
        <RunActions run={view} viewerId={viewer.userId} />
        {view.lastError && view.status === "draft" && <LastError text={view.lastError} />}
      </div>
      {hasResults(view.status) ? (
        <>
          <RunResults runId={view.id} period={view.period} />
          <RunAnomalies run={view} />
          <RunPayslips runId={view.id} />
        </>
      ) : (
        <NoResultsYet run={view} />
      )}
    </div>
  );
}

/** Why the last compute stopped: a data problem it could not get past, in the API's words. */
function LastError({ text }: { text: string }) {
  return (
    <p role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-4 py-3 text-md text-fg" data-testid="run-last-error">
      <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
      <span>
        <span className="font-medium">The last compute stopped.</span> {text} Fix the record, then compute again.
      </span>
    </p>
  );
}

/** A draft or computing run has nothing to show yet; say what comes. */
function NoResultsYet({ run }: { run: RunView }) {
  const computing = run.status === "computing";
  return (
    <div className="flex flex-col items-center gap-3 rounded-card border border-dashed border-grout-strong px-6 py-14 text-center" data-testid="run-no-results">
      <Calculator aria-hidden className="size-8 text-fg-muted" />
      <h2 className="text-lg text-fg">{computing ? "Working out every payslip" : "Not computed yet"}</h2>
      <p className="max-w-prose text-md text-fg-muted">
        {computing
          ? "The totals, the anomalies and the payslips appear here as soon as the compute finishes. The stepper above shows how far it has got."
          : "Computing works out every payslip from the month's attendance, leave and pay, then checks them. The totals, anomalies and payslips appear here."}
      </p>
    </div>
  );
}

function NoSuchRun() {
  return (
    <div className="flex flex-col items-start gap-4" data-testid="run-missing">
      <h2 className="text-2xl text-fg">There is no such run</h2>
      <p className="max-w-prose text-md text-fg-muted">This link does not lead to a payroll run. Check that it was copied in full, or pick the run from the list.</p>
      <Button asChild variant="secondary">
        <Link href="/app/payroll">
          <ArrowLeft aria-hidden />
          All runs
        </Link>
      </Button>
    </div>
  );
}
