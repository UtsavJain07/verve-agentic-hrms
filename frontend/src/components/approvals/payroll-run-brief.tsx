import Link from "next/link";
import { ArrowUpRight, Stamp, UsersRound } from "lucide-react";

import { RunTotalsList } from "@/components/payroll/run-totals";
import { SeverityChip } from "@/components/payroll/severity-chip";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { preparedBy, type PayrollRunSubjectView } from "@/lib/approvals/subjects";
import type { RunTotals } from "@/lib/payroll/views";

const COUNT = new Intl.NumberFormat("en-IN");

interface PayrollRunBriefProps {
  subject: PayrollRunSubjectView;
  /**
   * The run's totals, read from its summary when the card opens and only for
   * viewers who run payroll: "loading" while they load, null for anyone else.
   * The approval itself carries no money, since admins can list approvals.
   */
  totals: RunTotals | "loading" | null;
}

/**
 * What a payroll approval is about: the month, how many people, who
 * prepared it (they may not finalize it), the anomalies still open and, for
 * HR, what goes out. Approving opens the finalize dialog, where the month
 * is typed before anything is decided.
 */
export function PayrollRunBrief({ subject, totals }: PayrollRunBriefProps) {
  const open = (["medium", "low", "high"] as const).filter((level) => subject.openAnomalies[level] > 0);
  return (
    <section
      aria-labelledby="payroll-brief-heading"
      className="flex flex-col gap-4 rounded-tile border border-grout bg-surface-2/60 p-4"
      data-testid="payroll-run-brief"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <h3 id="payroll-brief-heading" className="text-base font-medium text-fg">
          Payroll run
        </h3>
        <Button asChild variant="ghost" size="sm">
          <Link href={`/app/payroll/runs/${subject.runId}`}>
            <ArrowUpRight aria-hidden />
            Open the run
          </Link>
        </Button>
      </div>

      <dl className="grid gap-x-6 gap-y-3 text-md sm:grid-cols-2">
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">People</dt>
          <dd className="text-fg tabular-nums">{COUNT.format(subject.employees)}</dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">Prepared by</dt>
          <dd className="flex items-center gap-1.5 text-fg">
            <UsersRound aria-hidden className="size-3.5 shrink-0 text-fg-muted" />
            {preparedBy(subject)}
          </dd>
        </div>
        <div className="flex flex-col gap-1 sm:col-span-2">
          <dt className="text-xs text-fg-muted">Open anomalies</dt>
          <dd className="flex flex-wrap items-center gap-2 text-fg" data-testid="payroll-open-anomalies">
            {open.length === 0 ? "None" : open.map((level) => <SeverityChip key={level} severity={level} count={subject.openAnomalies[level]} />)}
          </dd>
        </div>
      </dl>

      {totals === "loading" && <Skeleton className="h-28" />}
      {totals !== "loading" && totals !== null && <RunTotalsList totals={totals} />}

      <p className="flex items-start gap-2 text-sm text-fg-muted">
        <Stamp aria-hidden className="mt-0.5 size-3.5 shrink-0" />
        Approving opens the finalize dialog: type the month there to release the payslips.
      </p>
    </section>
  );
}
