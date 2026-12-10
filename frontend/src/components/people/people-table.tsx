"use client";
// TanStack Table and Virtual keep their own state in stable objects that the
// React Compiler cannot see change, so this file opts out of its memoisation.
"use no memo";

import { useEffect, useState } from "react";
import { createColumnHelper, tableFeatures, useTable } from "@tanstack/react-table";
import { useWindowVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown } from "lucide-react";

import { DepartmentChip } from "@/components/verve/department-chip";
import type { EmployeeCard, PeopleSort } from "@/lib/api/types";
import { formatDate } from "@/lib/people/dates";
import { cn } from "@/lib/utils";

import { MORPHING_AVATARS, PersonLink } from "./person-link";
import { PersonStatus } from "./person-status";

/** Every row is exactly this tall, so the virtualizer never has to measure one. */
const ROW_HEIGHT = 60;

const features = tableFeatures({
  // Per-column settings the rendering below reads: responsive visibility and the API sort key.
  columnMeta: {} as { className?: string; sortKey?: PeopleSort },
});
const column = createColumnHelper<typeof features, EmployeeCard>();

const columns = column.columns([
  column.accessor("name", {
    header: "Person",
    meta: { sortKey: "name", className: "w-[62%] sm:w-[40%] md:w-[30%] xl:w-[24%]" },
    cell: (info) => (
      <PersonLink person={info.row.original} detail={info.row.original.work_email} stretch morph={info.row.index < MORPHING_AVATARS} />
    ),
  }),
  column.accessor("code", {
    header: "Code",
    meta: { sortKey: "code", className: "hidden w-28 xl:table-cell" },
    cell: (info) => <span className="font-mono text-sm text-fg-muted">{info.getValue()}</span>,
  }),
  column.accessor("title", {
    header: "Title",
    meta: { className: "hidden md:table-cell" },
    cell: (info) => (
      <span className="block truncate">
        {info.getValue()} <span className="text-fg-muted">· {info.row.original.grade}</span>
      </span>
    ),
  }),
  column.accessor((person) => person.department.name, {
    id: "department",
    header: "Department",
    meta: { className: "w-36 lg:w-44" },
    cell: (info) => <DepartmentChip name={info.getValue()} hue={info.row.original.department.hue} />,
  }),
  column.accessor((person) => person.location.city, {
    id: "location",
    header: "Location",
    meta: { className: "hidden w-28 lg:table-cell" },
  }),
  column.accessor((person) => person.manager?.name ?? "", {
    id: "manager",
    header: "Manager",
    meta: { className: "hidden w-44 2xl:table-cell" },
    cell: (info) => info.getValue() || <span className="text-fg-muted">None</span>,
  }),
  column.accessor("status", {
    header: "Status",
    meta: { className: "hidden w-36 sm:table-cell" },
    cell: (info) => <PersonStatus status={info.getValue()} />,
  }),
  column.accessor("join_date", {
    header: "Joined",
    meta: { sortKey: "join_date", className: "hidden w-32 lg:table-cell" },
    cell: (info) => <span className="whitespace-nowrap text-fg-muted">{formatDate(info.getValue())}</span>,
  }),
]);

interface PeopleTableProps {
  people: EmployeeCard[];
  sort: PeopleSort;
  onSort: (sort: PeopleSort) => void;
  /** Called when the last rows come into view, to fetch the next page. */
  onNearEnd: () => void;
}

/**
 * The directory as a table. It is a real <table> (headers, rows and cells for
 * screen readers), but only the rows on screen exist in the page: the rows
 * above and below are stood in for by two spacer rows of the right height.
 * Scrolling near the end asks for the next page.
 */
export function PeopleTable({ people, sort, onSort, onNearEnd }: PeopleTableProps) {
  const table = useTable({ features, columns, data: people, getRowId: (person) => person.id });
  const rows = table.getRowModel().rows;

  // Where the table body starts on the page, which the window virtualizer needs to place rows.
  const [scrollMargin, setScrollMargin] = useState(0);
  function measureBody(body: HTMLTableSectionElement | null) {
    if (body === null) {
      return;
    }
    const update = () => setScrollMargin(body.getBoundingClientRect().top + window.scrollY);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(document.body);
    return () => observer.disconnect();
  }

  const virtualizer = useWindowVirtualizer({
    count: rows.length,
    estimateSize: () => ROW_HEIGHT,
    overscan: 8,
    scrollMargin,
  });
  const items = virtualizer.getVirtualItems();
  const first = items[0];
  const last = items.at(-1);
  const paddingTop = first ? first.start - scrollMargin : 0;
  const paddingBottom = last ? virtualizer.getTotalSize() - (last.end - scrollMargin) : 0;

  const lastIndex = last?.index ?? -1;
  useEffect(() => {
    if (lastIndex >= rows.length - 8) {
      onNearEnd();
    }
  }, [lastIndex, rows.length, onNearEnd]);

  return (
    <table className="w-full table-fixed border-separate border-spacing-0 text-md" aria-rowcount={rows.length + 1}>
      <thead className="sticky top-16 z-10">
        {table.getHeaderGroups().map((group) => (
          <tr key={group.id} aria-rowindex={1}>
            {group.headers.map((header) => {
              const meta = header.column.columnDef.meta;
              const sortKey = meta?.sortKey;
              const sorted = sortKey !== undefined && sortKey === sort;
              return (
                <th
                  key={header.id}
                  scope="col"
                  aria-sort={sorted ? "ascending" : undefined}
                  className={cn(
                    "h-11 border-b border-grout-strong bg-bg/90 px-3 text-left text-sm font-medium text-fg-muted backdrop-blur-md",
                    meta?.className,
                  )}
                >
                  {sortKey ? (
                    <button
                      type="button"
                      onClick={() => onSort(sortKey)}
                      className={cn("inline-flex items-center gap-1 rounded-[4px] hover:text-fg", sorted && "text-fg")}
                    >
                      <table.FlexRender header={header} />
                      <ArrowDown aria-hidden className={cn("size-3.5", sorted ? "opacity-100" : "opacity-0")} />
                    </button>
                  ) : (
                    <table.FlexRender header={header} />
                  )}
                </th>
              );
            })}
          </tr>
        ))}
      </thead>
      <tbody ref={measureBody}>
        {/* Spacers span no columns on purpose: a colSpan counting the columns CSS hides on small screens would add a phantom column. */}
        {paddingTop > 0 && (
          <tr aria-hidden>
            <td style={{ height: paddingTop }} />
          </tr>
        )}
        {items.map((item) => {
          const row = rows[item.index];
          if (!row) {
            return null;
          }
          return (
            <tr
              key={row.id}
              aria-rowindex={item.index + 2}
              className="group/row relative transition-colors duration-hover hover:bg-surface-2"
              style={{ height: ROW_HEIGHT }}
            >
              {row.getAllCells().map((cell) => (
                <td
                  key={cell.id}
                  className={cn("truncate border-b border-grout px-3", cell.column.columnDef.meta?.className)}
                >
                  <table.FlexRender cell={cell} />
                </td>
              ))}
            </tr>
          );
        })}
        {paddingBottom > 0 && (
          <tr aria-hidden>
            <td style={{ height: paddingBottom }} />
          </tr>
        )}
      </tbody>
    </table>
  );
}
