"use client";

import { useState } from "react";

import { SegmentedChoice } from "@/components/ui/segmented-choice";
import { DepartmentChip } from "@/components/verve/department-chip";
import { METRIC_LABELS, metricOf, rankDepartments, type DepartmentMetric } from "@/lib/payroll/departments";
import { formatRupees } from "@/lib/payroll/money";
import type { DepartmentPayView } from "@/lib/payroll/views";
import { cn } from "@/lib/utils";

import { useFirstView } from "./use-first-view";

const METRICS: readonly { value: DepartmentMetric; label: string }[] = [
  { value: "gross", label: "Gross" },
  { value: "net", label: "Net" },
  { value: "cost", label: "Cost" },
];

const PEOPLE = new Intl.NumberFormat("en-IN");

interface DepartmentPayBarsProps {
  departments: readonly DepartmentPayView[];
  /** "October 2026", for the table's caption. */
  period: string;
  className?: string;
}

/**
 * The run per department as ranked bars, largest first, by gross pay, net
 * pay or cost (gross plus the employer's contributions). One measure at a
 * time, so every bar has one colour; a department's own colour shows only
 * in the small tile beside its name. Bars grow from their baseline the first
 * time they come into view. Screen readers get all three measures as a table.
 */
export function DepartmentPayBars({ departments, period, className }: DepartmentPayBarsProps) {
  const [metric, setMetric] = useState<DepartmentMetric>("gross");
  const [ref, seen] = useFirstView<HTMLUListElement>();
  const ranked = rankDepartments(departments, metric);

  if (departments.length === 0) {
    return <p className="text-md text-fg-muted">No departments in this run yet.</p>;
  }

  return (
    <div className={cn("flex flex-col gap-4", className)} data-testid="department-bars" data-metric={metric}>
      <SegmentedChoice legend="Measure departments by" hideLegend choices={METRICS} value={metric} onChange={setMetric} className="max-w-xs" />
      <ul ref={ref} aria-hidden className="flex flex-col gap-0.5">
        {ranked.map(({ row, amount, fraction, share }, index) => (
          <li
            key={row.id}
            className="group/row relative grid grid-cols-[minmax(0,8.5rem)_minmax(0,1fr)] items-center gap-3 rounded-tile px-2 py-1.5 hover:bg-surface-2 sm:grid-cols-[minmax(0,11rem)_minmax(0,1fr)]"
          >
            {row.hue === null ? (
              <span className="truncate text-md text-fg">{row.name}</span>
            ) : (
              <DepartmentChip name={row.name} hue={row.hue} className="text-md text-fg" />
            )}
            <span className="flex min-w-0 items-center gap-2 border-l border-grout-strong pl-0.5">
              {fraction > 0 && (
                <span
                  className={cn("h-3.5 rounded-r-[4px] bg-terracotta", seen ? "grow-bar" : "scale-x-0 motion-reduce:scale-x-100")}
                  style={{ width: `calc((100% - 5.5rem) * ${fraction})`, "--stagger": index }}
                />
              )}
              <span className="text-md whitespace-nowrap text-fg tabular-nums">{formatRupees(amount, { compact: true })}</span>
            </span>
            <span className="pointer-events-none absolute -top-7 right-2 z-10 rounded-[6px] border border-grout-strong bg-surface-3 px-2 py-0.5 text-xs whitespace-nowrap text-fg opacity-0 shadow-glaze transition-opacity duration-hover group-hover/row:opacity-100">
              {Math.round(share * 100)}% of {METRIC_LABELS[metric].toLowerCase()} · {PEOPLE.format(row.employees)} {row.employees === 1 ? "person" : "people"}
            </span>
          </li>
        ))}
      </ul>
      <table className="sr-only">
        <caption>Pay by department in {period}</caption>
        <thead>
          <tr>
            <th scope="col">Department</th>
            <th scope="col">People</th>
            <th scope="col">{METRIC_LABELS.gross}</th>
            <th scope="col">{METRIC_LABELS.net}</th>
            <th scope="col">{METRIC_LABELS.cost}</th>
          </tr>
        </thead>
        <tbody>
          {ranked.map(({ row }) => (
            <tr key={row.id}>
              <th scope="row">{row.name}</th>
              <td>{PEOPLE.format(row.employees)}</td>
              <td>{formatRupees(row.gross, { paise: true })}</td>
              <td>{formatRupees(row.net, { paise: true })}</td>
              <td>{formatRupees(metricOf(row, "cost"), { paise: true })}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
