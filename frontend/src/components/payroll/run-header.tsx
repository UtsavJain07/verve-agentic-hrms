"use client";

import { useState } from "react";

import { StateStepper } from "@/components/verve/state-stepper";
import { useMinuteClock } from "@/lib/browser/use-minute-clock";
import { formatRelativeTime } from "@/lib/notifications/format";
import { periodLabel } from "@/lib/payroll/period";
import { RUN_STATUS_LABELS, RUN_STEPS, progressText } from "@/lib/payroll/status";
import type { Actor, RunView } from "@/lib/payroll/views";

import { RunStatusBadge } from "./run-status-badge";

const COUNT = new Intl.NumberFormat("en-IN");

interface Deed {
  label: string;
  actor: Actor;
  at: string | null;
}

/** Who did what to the run so far, in the order it happened. */
function deedsOf(run: RunView): Deed[] {
  const deeds: (Deed | null)[] = [
    run.computedBy && { label: "Computed", actor: run.computedBy, at: run.computedAt },
    run.submittedBy && { label: "Submitted", actor: run.submittedBy, at: run.submittedAt },
    run.finalizedBy && { label: "Finalized", actor: run.finalizedBy, at: run.finalizedAt },
    run.paidBy && { label: "Marked paid", actor: run.paidBy, at: run.paidAt },
  ];
  return deeds.filter((deed): deed is Deed => deed !== null);
}

/**
 * The run's month and where it stands: the status in words, the full
 * stepper (with the compute's progress while it runs), who did each step,
 * and the rules version it was computed under. A change of status is
 * announced to screen readers; progress ticks are not, to keep it quiet.
 */
export function RunHeader({ run, fy }: { run: RunView; fy: string }) {
  const now = useMinuteClock();
  const label = periodLabel(run.period);
  const progress = run.progress && run.progress.total > 0 ? { ...run.progress, text: progressText(run.progress.done, run.progress.total) } : null;
  const [shownStatus, setShownStatus] = useState(run.status);
  const [announcement, setAnnouncement] = useState("");
  if (shownStatus !== run.status) {
    setShownStatus(run.status);
    setAnnouncement(`The ${label} run is now ${RUN_STATUS_LABELS[run.status].toLowerCase()}.`);
  }

  return (
    <section aria-labelledby="run-heading" className="glaze flex flex-col gap-6 rounded-card p-5 sm:p-6" data-testid="run-header" data-status={run.status}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex min-w-0 flex-col gap-1">
          <h2 id="run-heading" className="text-2xl text-fg" data-testid="run-period">
            {label}
          </h2>
          <p className="text-md text-fg-muted">
            Financial year {fy.replace(/^FY/, "")}
            {run.employees !== null && `, ${COUNT.format(run.employees)} ${run.employees === 1 ? "person" : "people"}`}
          </p>
        </div>
        <RunStatusBadge status={run.status} />
      </div>

      <StateStepper steps={RUN_STEPS} current={run.status} complete={run.status === "paid"} progress={progress} label={`Status of the ${label} run`} />

      <dl className="grid gap-x-6 gap-y-3 text-md sm:grid-cols-2 lg:grid-cols-4">
        {deedsOf(run).map((deed) => (
          <div key={deed.label} className="flex min-w-0 flex-col gap-0.5">
            <dt className="text-xs text-fg-muted">{deed.label}</dt>
            <dd className="truncate text-fg">
              {deed.actor.name}
              {deed.at && <span className="text-fg-muted">, {formatRelativeTime(deed.at, now)}</span>}
            </dd>
          </div>
        ))}
        <div className="flex min-w-0 flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">Rules version</dt>
          <dd className="truncate font-mono text-sm text-fg" data-testid="run-rules-version">
            {run.rulesVersion ?? <span className="font-sans text-md text-fg-muted">Set by the first compute</span>}
          </dd>
        </div>
      </dl>

      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
    </section>
  );
}
