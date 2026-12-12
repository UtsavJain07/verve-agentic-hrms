"use client";

import { useQuery } from "@tanstack/react-query";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Skeleton } from "@/components/ui/skeleton";
import { NumberTicker } from "@/components/verve/number-ticker";
import { summaryOf } from "@/lib/payroll/map";
import { toAmount, type Money } from "@/lib/payroll/money";
import { periodLabel } from "@/lib/payroll/period";
import { summaryOptions } from "@/lib/payroll/queries";
import type { RunTotals } from "@/lib/payroll/views";
import { departmentsOptions } from "@/lib/people/queries";
import { cn } from "@/lib/utils";

import { DepartmentPayBars } from "./department-pay-bars";
import { PaySankey } from "./pay-sankey";

/**
 * What a computed run pays: the totals as tickers that roll up on first
 * view, the sankey from the cost to company to take-home pay, and the
 * departments side by side. Department colours come from the departments
 * list once it has loaded.
 */
export function RunResults({ runId, period }: { runId: string; period: string }) {
  const summary = useQuery(summaryOptions(runId));
  const departments = useQuery(departmentsOptions());

  if (summary.isPending) {
    return (
      <div role="status" className="flex flex-col gap-grout">
        <span className="sr-only">Loading the run&apos;s totals</span>
        <Skeleton className="h-24" />
        <Skeleton className="h-96 rounded-card" />
      </div>
    );
  }
  if (summary.isError) {
    return <InlineProblem error={summary.error} onRetry={() => void summary.refetch()} />;
  }

  const hues = new Map((departments.data ?? []).map((department) => [department.id, department.hue]));
  const view = summaryOf(summary.data, hues);
  const label = periodLabel(period);
  return (
    <section aria-labelledby="run-pay-heading" className="flex flex-col gap-grout" data-testid="run-results">
      <h2 id="run-pay-heading" className="text-xl text-fg">
        What {label} pays
      </h2>
      <Tickers totals={view} />
      <div className="glaze flex flex-col gap-4 rounded-card p-5 sm:p-6">
        <h3 className="text-lg text-fg">From cost to company to take-home pay</h3>
        <PaySankey totals={view} components={view.components} period={period} />
      </div>
      <div className="glaze flex flex-col gap-4 rounded-card p-5 sm:p-6">
        <h3 className="text-lg text-fg">By department</h3>
        <DepartmentPayBars departments={view.departments} period={period} />
      </div>
    </section>
  );
}

interface Tile {
  label: string;
  value: Money | number;
  money: boolean;
  strong?: boolean;
}

/** The run's totals as rolling counters: rupees to the rupee, people as a count. */
function Tickers({ totals }: { totals: RunTotals }) {
  const tiles: Tile[] = [
    { label: "Net pay", value: totals.net, money: true, strong: true },
    { label: "Gross pay", value: totals.gross, money: true },
    { label: "Deductions", value: totals.deductions, money: true },
    { label: "Employer contributions", value: totals.employer, money: true },
    { label: "People", value: totals.employees, money: false },
  ];
  return (
    <dl className="grid grid-cols-2 gap-grout md:grid-cols-3 xl:grid-cols-5" data-testid="run-tickers">
      {tiles.map((tile) => (
        <div key={tile.label} className="glaze flex min-w-0 flex-col gap-1 rounded-card px-4 py-3">
          <dt className="text-sm text-fg-muted">{tile.label}</dt>
          <dd className={cn("truncate text-xl tabular-nums sm:text-2xl", tile.strong ? "font-semibold text-fg" : "text-fg")} data-ticker={tile.label}>
            {tile.money && "₹"}
            <NumberTicker value={Math.round(toAmount(tile.value))} />
          </dd>
        </div>
      ))}
    </dl>
  );
}
