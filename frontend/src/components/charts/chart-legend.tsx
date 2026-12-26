import type { Plot } from "@/lib/charts/data";
import { formatMeasure } from "@/lib/charts/format";
import { seriesColor } from "@/lib/charts/palette";

const PERCENT = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

interface LegendEntry {
  name: string;
  color: string;
  /** The value and share, for a ring's slices. */
  detail?: string;
}

/** The legend's entries: one per series when there are several, and one per slice of a ring. */
export function legendEntries(plot: Plot, unit: string | null | undefined): LegendEntry[] {
  switch (plot.kind) {
    case "bar":
    case "stacked_bar":
    case "line":
    case "area":
      return plot.series.length < 2 ? [] : plot.series.map((series, index) => ({ name: series.name, color: seriesColor(index, series.name) }));
    case "pie": {
      const total = plot.slices.reduce((sum, slice) => sum + slice.value, 0);
      return plot.slices.map((slice, index) => ({
        name: slice.label,
        color: seriesColor(index, slice.label),
        detail: `${formatMeasure(slice.value, unit)} · ${PERCENT.format(total === 0 ? 0 : (slice.value / total) * 100)}%`,
      }));
    }
    case "kpi":
    case "empty":
    case "table":
      return [];
  }
}

/**
 * Names each colour of a chart beside a swatch of it, so no series is known
 * by its colour alone. The text keeps the theme's text colours.
 */
export function ChartLegend({ entries, vertical = false }: { entries: readonly LegendEntry[]; vertical?: boolean }) {
  if (entries.length === 0) {
    return null;
  }
  return (
    <ul aria-label="Legend" className={vertical ? "flex min-w-0 flex-col gap-2" : "flex flex-wrap gap-x-4 gap-y-1.5"}>
      {entries.map((entry) => (
        <li key={entry.name} className="flex min-w-0 items-center gap-2 text-sm text-fg">
          <span aria-hidden className="size-2.5 shrink-0 rounded-[3px]" style={{ background: entry.color }} />
          <span className="min-w-0 truncate">{entry.name}</span>
          {entry.detail && <span className="ml-auto pl-2 whitespace-nowrap text-fg-muted tabular-nums">{entry.detail}</span>}
        </li>
      ))}
    </ul>
  );
}
