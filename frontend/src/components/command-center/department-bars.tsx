import Link from "next/link";

import { DepartmentChip } from "@/components/verve/department-chip";
import { Tile } from "@/components/verve/tile";
import type { components } from "@/lib/api/schema";

type DepartmentHeadcount = components["schemas"]["DepartmentHeadcount"];

/**
 * Headcount per department as ranked horizontal bars, largest first. One
 * series, so one colour for every bar; the department's own colour appears
 * only as the small tile beside its name. Each row opens the directory
 * filtered to that department, and hovering or focusing a row shows its
 * share of the headcount.
 */
export function DepartmentBars({ rows, headcount }: { rows: DepartmentHeadcount[]; headcount: number }) {
  const largest = Math.max(1, ...rows.map((row) => row.headcount));

  return (
    <Tile tilt={false} className="h-full">
      <div className="flex items-baseline justify-between gap-3">
        <h2 id="departments-heading" className="text-lg text-fg">
          Headcount by department
        </h2>
        <p className="text-sm text-fg-muted">{rows.length} departments</p>
      </div>
      {rows.length === 0 ? (
        <p className="mt-6 text-md text-fg-muted">No departments yet.</p>
      ) : (
        <ul aria-labelledby="departments-heading" className="mt-5 flex flex-col gap-0.5">
          {rows.map((row, index) => {
            const share = headcount === 0 ? 0 : Math.round((row.headcount / headcount) * 100);
            return (
              <li key={row.department.id}>
                <Link
                  href={`/app/people?department=${row.department.id}`}
                  className="group/row relative grid grid-cols-[minmax(0,8.5rem)_minmax(0,1fr)] items-center gap-3 rounded-tile px-2 py-1.5 transition-colors duration-hover hover:bg-surface-2 sm:grid-cols-[minmax(0,11rem)_minmax(0,1fr)]"
                >
                  <DepartmentChip name={row.department.name} hue={row.department.hue} className="text-md text-fg" />
                  <span className="flex min-w-0 items-center gap-2 border-l border-grout-strong pl-0.5">
                    {row.headcount > 0 && (
                      <span
                        aria-hidden
                        className="grow-bar h-3.5 rounded-r-[4px] bg-terracotta transition-opacity duration-hover group-hover/row:opacity-85"
                        style={{ width: `calc((100% - 2.75rem) * ${row.headcount / largest})`, "--stagger": index }}
                      />
                    )}
                    <span className="text-md text-fg tabular-nums">{row.headcount}</span>
                  </span>
                  <span className="pointer-events-none absolute -top-7 right-2 z-10 rounded-[6px] border border-grout-strong bg-surface-3 px-2 py-0.5 text-xs whitespace-nowrap text-fg opacity-0 shadow-glaze transition-opacity duration-hover group-hover/row:opacity-100 group-focus-visible/row:opacity-100">
                    {share}% of headcount
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </Tile>
  );
}
