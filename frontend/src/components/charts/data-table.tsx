import { columnLabel, dateGrain, formatCell, unitSuffix } from "@/lib/charts/format";
import type { ChartData } from "@/lib/charts/spec";
import { cn } from "@/lib/utils";

interface DataTableProps {
  /** Unique on the page: the caption's id is made from it. */
  id: string;
  data: ChartData;
  /** What the table holds, such as "Leavers by department". */
  caption: string;
  /** Show the caption, as when the table is the answer itself; otherwise it is for screen readers. */
  captionVisible?: boolean;
  className?: string;
}

/**
 * Every row of an answer as a table: the same data any chart draws, for
 * reading value by value and for screen readers. Numbers align right; the
 * measures carry their unit. A table wider or longer than its space scrolls
 * inside its own frame, which the keyboard can reach.
 */
export function DataTable({ id, data, caption, captionVisible = false, className }: DataTableProps) {
  const { columns, rows, spec } = data;
  const measures = new Set(spec.y ?? []);
  const captionId = `${id}-table-caption`;
  const grains = columns.map((column, index) => (column.kind === "date" ? dateGrain(rows.map((row) => String(row[index] ?? ""))) : "day"));

  return (
    <div
      role="group"
      aria-labelledby={captionId}
      // Focusable so the keyboard can scroll it when it overflows its frame.
      tabIndex={0}
      className={cn("max-h-96 overflow-auto rounded-tile border border-grout-strong bg-surface-1", className)}
    >
      <table className="w-full border-collapse text-sm">
        <caption id={captionId} className={captionVisible ? "px-3 pt-2.5 pb-1 text-left text-sm text-fg-muted" : "sr-only"}>
          {caption}
        </caption>
        <thead className="sticky top-0 bg-surface-2">
          <tr>
            {columns.map((column) => (
              <th
                key={column.name}
                scope="col"
                className={cn("border-b border-grout-strong px-3 py-2 font-medium whitespace-nowrap text-fg", column.kind === "number" ? "text-right" : "text-left")}
              >
                {columnLabel(column.name)}
                {measures.has(column.name) && unitSuffix(spec.unit)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td colSpan={Math.max(1, columns.length)} className="px-3 py-3 text-fg-muted">
                No rows.
              </td>
            </tr>
          ) : (
            rows.map((row, rowIndex) => (
              <tr key={rowIndex} className="border-b border-grout last:border-b-0">
                {columns.map((column, index) => (
                  <td
                    key={column.name}
                    // The value exactly as the API sent it, beside the formatted one, for tools that compare the two.
                    data-value={row[index] === null || row[index] === undefined ? "" : String(row[index])}
                    className={cn("px-3 py-1.5 text-fg", column.kind === "number" && "text-right tabular-nums")}
                  >
                    {formatCell(row[index] ?? null, column.kind, measures.has(column.name) ? spec.unit : null, grains[index])}
                  </td>
                ))}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}
