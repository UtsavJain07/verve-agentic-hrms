import { formatRupees } from "@/lib/payroll/money";
import type { RunTotals } from "@/lib/payroll/views";
import { cn } from "@/lib/utils";

const COUNT = new Intl.NumberFormat("en-IN");

/** A run's totals as a short list of figures: people, gross, deductions, net and the employer's share. */
export function RunTotalsList({ totals, className }: { totals: RunTotals; className?: string }) {
  const facts = [
    { label: "People", value: COUNT.format(totals.employees) },
    { label: "Gross pay", value: formatRupees(totals.gross) },
    { label: "Deductions", value: formatRupees(totals.deductions) },
    { label: "Net pay", value: formatRupees(totals.net), strong: true },
    { label: "Employer contributions", value: formatRupees(totals.employer) },
  ];
  return (
    <dl className={cn("grid grid-cols-2 gap-2 sm:grid-cols-3", className)} data-testid="run-totals">
      {facts.map((fact) => (
        <div key={fact.label} className="flex flex-col gap-0.5 rounded-tile bg-surface-1 px-3 py-2">
          <dt className="text-xs text-fg-muted">{fact.label}</dt>
          <dd className={cn("text-lg tabular-nums", fact.strong ? "font-semibold text-fg" : "text-fg")}>{fact.value}</dd>
        </div>
      ))}
    </dl>
  );
}
