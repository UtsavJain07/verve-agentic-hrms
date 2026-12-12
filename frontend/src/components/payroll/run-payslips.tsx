"use client";

import { useState } from "react";
import Link from "next/link";
import { keepPreviousData, useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { LoaderCircle, Search, TriangleAlert } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select-field";
import { Skeleton } from "@/components/ui/skeleton";
import { useDebouncedValue } from "@/lib/browser/use-debounced-value";
import { formatRupees } from "@/lib/payroll/money";
import { runPayslipsOptions, summaryOptions } from "@/lib/payroll/queries";
import { formatDayCount, formatDays } from "@/lib/time/leave";
import { cn } from "@/lib/utils";

const COUNT = new Intl.NumberFormat("en-IN");

/** How long typing must pause before the search is sent. */
const SEARCH_PAUSE_MS = 300;

const NUMBER_CELL = "px-3 py-2.5 text-right tabular-nums whitespace-nowrap";

/**
 * Every payslip in the run, a page at a time: who, where, the days paid,
 * the money and open checks, filtered by department or a search on name or
 * code. Each name opens that payslip.
 */
export function RunPayslips({ runId }: { runId: string }) {
  const [department, setDepartment] = useState("");
  const [typed, setTyped] = useState("");
  const q = useDebouncedValue(typed.trim(), SEARCH_PAUSE_MS);
  const summary = useQuery(summaryOptions(runId));
  const payslips = useInfiniteQuery({ ...runPayslipsOptions(runId, { department, q }), placeholderData: keepPreviousData });
  const departments = summary.data?.by_department ?? [];
  const rows = payslips.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <section aria-labelledby="run-payslips-heading" className="glaze flex flex-col gap-4 rounded-card p-5 sm:p-6" data-testid="run-payslips">
      <h2 id="run-payslips-heading" className="text-xl text-fg">
        Payslips
      </h2>

      <div className="flex flex-wrap items-end gap-3">
        <SelectField label="Department" value={department} onChange={(event) => setDepartment(event.target.value)} className="w-full sm:w-64">
          <option value="">Every department</option>
          {departments.map((row) => (
            <option key={row.department_id} value={row.department_id}>
              {row.department_name}
            </option>
          ))}
        </SelectField>
        <label className="flex w-full flex-col gap-1.5 sm:w-72">
          <span className="text-sm text-fg-muted">Search</span>
          <span className="relative">
            <Search aria-hidden className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-fg-muted" />
            <input
              type="search"
              value={typed}
              onChange={(event) => setTyped(event.target.value)}
              placeholder="Name or employee code"
              className="h-10 w-full rounded-tile border border-grout-strong bg-surface-1 pr-3 pl-9 text-md text-fg placeholder:text-fg-muted"
            />
          </span>
        </label>
      </div>

      {payslips.isPending ? (
        <div role="status" className="flex flex-col gap-2">
          <span className="sr-only">Loading the payslips</span>
          {Array.from({ length: 5 }, (_, index) => (
            <Skeleton key={index} className="h-11" />
          ))}
        </div>
      ) : payslips.isError ? (
        <InlineProblem error={payslips.error} onRetry={() => void payslips.refetch()} />
      ) : rows.length === 0 ? (
        <p className="rounded-tile border border-dashed border-grout-strong px-4 py-6 text-md text-fg-muted">No payslips match.</p>
      ) : (
        <div className={cn("-mx-1 overflow-x-auto px-1", payslips.isPlaceholderData && "opacity-60")}>
          <table className="w-full min-w-[56rem] border-separate border-spacing-0 text-md">
            <caption className="sr-only">Payslips in this run, with the days paid and the money for each person</caption>
            <thead>
              <tr className="text-left text-sm text-fg-muted">
                <th scope="col" className="border-b border-grout px-3 py-2 font-normal">
                  Person
                </th>
                <th scope="col" className="border-b border-grout px-3 py-2 font-normal">
                  Department
                </th>
                <th scope="col" className="border-b border-grout px-3 py-2 text-right font-normal">
                  Paid days
                </th>
                <th scope="col" className="border-b border-grout px-3 py-2 text-right font-normal">
                  Loss of pay
                </th>
                <th scope="col" className="border-b border-grout px-3 py-2 text-right font-normal">
                  Gross
                </th>
                <th scope="col" className="border-b border-grout px-3 py-2 text-right font-normal">
                  Deductions
                </th>
                <th scope="col" className="border-b border-grout px-3 py-2 text-right font-normal">
                  Net
                </th>
                <th scope="col" className="border-b border-grout px-3 py-2 text-right font-normal">
                  Open checks
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id} data-testid="run-payslip" className="hover:bg-surface-2">
                  <th scope="row" className="border-b border-grout px-3 py-2.5 text-left font-normal">
                    <Link href={`/app/payslips/${row.id}`} className="text-fg hover:underline">
                      {row.employee_name}
                    </Link>
                    <span className="block font-mono text-xs text-fg-muted">{row.employee_code}</span>
                  </th>
                  <td className="border-b border-grout px-3 py-2.5 text-fg-muted">{row.department_name}</td>
                  <td className={cn(NUMBER_CELL, "border-b border-grout text-fg")}>{formatDayCount(row.paid_days)}</td>
                  <td className={cn(NUMBER_CELL, "border-b border-grout text-fg-muted")}>{Number(row.lop_days) > 0 ? formatDays(row.lop_days) : "None"}</td>
                  <td className={cn(NUMBER_CELL, "border-b border-grout text-fg")}>{formatRupees(row.gross)}</td>
                  <td className={cn(NUMBER_CELL, "border-b border-grout text-fg")}>{formatRupees(row.deductions)}</td>
                  <td className={cn(NUMBER_CELL, "border-b border-grout font-medium text-fg")}>{formatRupees(row.net)}</td>
                  <td className={cn(NUMBER_CELL, "border-b border-grout")}>
                    {row.open_anomalies > 0 ? (
                      <span className="inline-flex items-center gap-1.5 text-fg">
                        <TriangleAlert aria-hidden className="size-3.5 text-marigold" />
                        {COUNT.format(row.open_anomalies)}
                      </span>
                    ) : (
                      <span className="text-fg-muted">None</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {payslips.hasNextPage && (
        <Button type="button" variant="secondary" className="self-start" disabled={payslips.isFetchingNextPage} onClick={() => void payslips.fetchNextPage()}>
          {payslips.isFetchingNextPage && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
          Show more payslips
        </Button>
      )}
    </section>
  );
}
