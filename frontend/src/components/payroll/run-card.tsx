"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight } from "lucide-react";

import { Skeleton } from "@/components/ui/skeleton";
import { StateStepper } from "@/components/verve/state-stepper";
import type { PayrollRun } from "@/lib/api/types";
import { runCardOf } from "@/lib/payroll/map";
import { formatRupees } from "@/lib/payroll/money";
import { periodLabel } from "@/lib/payroll/period";
import { summaryOptions } from "@/lib/payroll/queries";
import { RUN_STEPS, hasResults, progressText } from "@/lib/payroll/status";

import { RunStatusBadge } from "./run-status-badge";
import { useFirstView } from "./use-first-view";

const COUNT = new Intl.NumberFormat("en-IN");

/**
 * One run on the runs page: the month, where it stands (a compact stepper
 * and a status in words), how many people it pays, its net pay, and who
 * computed and finalized it. The net comes from the run's summary, read
 * once the card is first on screen. The whole card opens the run.
 */
export function RunCard({ run }: { run: PayrollRun }) {
  const [ref, seen] = useFirstView<HTMLElement>();
  const computed = hasResults(run.status);
  const summary = useQuery({ ...summaryOptions(run.id), enabled: seen && computed });
  const view = runCardOf(run, summary.data?.net ?? null);
  const label = periodLabel(view.period);
  const headingId = `run-${view.id}`;

  return (
    <article
      ref={ref}
      aria-labelledby={headingId}
      data-testid="run-card"
      data-period={view.period}
      data-status={view.status}
      className="glaze group relative flex h-full flex-col gap-5 rounded-card p-5 transition-transform duration-hover hover:-translate-y-px motion-reduce:transition-none motion-reduce:hover:translate-y-0"
    >
      <div className="flex items-start justify-between gap-3">
        <h2 id={headingId} className="text-xl text-fg">
          <Link href={`/app/payroll/runs/${view.id}`} className="after:absolute after:inset-0 after:rounded-card">
            {label}
          </Link>
        </h2>
        <RunStatusBadge status={view.status} />
      </div>

      <div className="flex flex-col gap-2">
        <StateStepper steps={RUN_STEPS} current={view.status} variant="compact" complete={view.status === "paid"} label={`Status of the ${label} run`} />
        {view.progress && view.progress.total > 0 && (
          <p className="text-sm text-fg-muted tabular-nums" data-testid="run-card-progress">
            Computing: {progressText(view.progress.done, view.progress.total)}
          </p>
        )}
      </div>

      <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-md">
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">People</dt>
          <dd className="text-fg tabular-nums">{view.employees === null ? "Not computed yet" : COUNT.format(view.employees)}</dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">Net pay</dt>
          <dd className="text-fg tabular-nums" data-testid="run-card-net">
            {view.net !== null ? formatRupees(view.net, { compact: true }) : computed && !summary.isError ? <Skeleton className="h-6 w-20" /> : "Not yet"}
          </dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">Computed by</dt>
          <dd className="truncate text-fg">{view.computedBy?.name ?? "No one yet"}</dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">Finalized by</dt>
          <dd className="truncate text-fg">{view.finalizedBy?.name ?? "No one yet"}</dd>
        </div>
      </dl>

      <ArrowRight
        aria-hidden
        className="absolute right-5 bottom-5 size-4 text-fg-muted transition-transform duration-hover group-hover:translate-x-0.5 motion-reduce:transition-none"
      />
    </article>
  );
}
