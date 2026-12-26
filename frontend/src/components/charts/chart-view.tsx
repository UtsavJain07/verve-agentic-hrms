import type { ReactNode } from "react";

import { prepareChart, type Plot } from "@/lib/charts/data";
import type { ChartSize } from "@/lib/charts/geometry";
import type { ChartSpec, ResultCell, ResultColumn } from "@/lib/charts/spec";
import { summarise } from "@/lib/charts/summary";
import { cn } from "@/lib/utils";

import { BarChart } from "./bar-chart";
import { ChartLegend, legendEntries } from "./chart-legend";
import { DataTable } from "./data-table";
import { KpiTile } from "./kpi-tile";
import { LineChart } from "./line-chart";
import { PieChart } from "./pie-chart";
import { StackedBarChart } from "./stacked-bar-chart";

export interface ChartViewProps {
  /** Unique on the page, such as "dashboard-headcount": the ids inside are made from it. */
  id: string;
  spec: ChartSpec;
  columns: readonly ResultColumn[];
  rows: readonly (readonly ResultCell[])[];
  /** "tile" for a dashboard tile or a card in Vera's drawer, "wide" for a chart on its own. */
  size?: ChartSize;
  /** The title as a heading of this level; plain caption text without one. */
  headingLevel?: 2 | 3 | 4;
  /** Count a KPI's digits up (inside islands only). */
  rolling?: boolean;
  className?: string;
}

const HEADINGS = { 2: "h2", 3: "h3", 4: "h4" } as const;

interface DrawingArgs {
  plot: Plot;
  summaryId: string;
  summary: string;
  unit: string | null | undefined;
  size: ChartSize;
  rolling: boolean;
}

/** The drawing for one plot; null for a table, which the figure shows in full instead. */
function drawingOf({ plot, summaryId, summary, unit, size, rolling }: DrawingArgs): ReactNode {
  const common = { summaryId, summary, unit, size };
  switch (plot.kind) {
    case "bar":
      return <BarChart plot={plot} {...common} />;
    case "stacked_bar":
      return <StackedBarChart plot={plot} {...common} />;
    case "line":
    case "area":
      return <LineChart plot={plot} {...common} />;
    case "pie":
      return <PieChart plot={plot} {...common} />;
    case "kpi":
      return <KpiTile label={plot.label} value={plot.value} unit={unit} rolling={rolling} />;
    case "empty":
      return <p className="py-6 text-md text-fg-muted">No rows to show.</p>;
    case "table":
      return null;
  }
}

/**
 * An analytics answer drawn as its spec says: bars, stacked bars, lines,
 * areas, a ring, one figure or a table. Every chart is a figure: its title in
 * the caption, the drawing named by a sentence that reads out what it shows,
 * a legend when colours tell series apart, and "Show as table" with every
 * row. A spec the rows do not fit is shown as a table, with the reason. It is
 * plain SVG and CSS with no hooks, so the server can render it and send no
 * script for it.
 */
export function ChartView({ id, spec, columns, rows, size = "tile", headingLevel, rolling = false, className }: ChartViewProps) {
  const data = { spec, columns, rows };
  const plot = prepareChart(data);
  const summaryId = `${id}-summary`;
  const captionId = `${id}-caption`;
  const Heading = headingLevel === undefined ? "p" : HEADINGS[headingLevel];
  const legend = legendEntries(plot, spec.unit);
  const drawing = drawingOf({ plot, summaryId, summary: summarise(plot, spec.title, spec.unit), unit: spec.unit, size, rolling });

  return (
    <figure aria-labelledby={captionId} data-chart-type={spec.type} data-chart-kind={plot.kind} className={cn("flex min-w-0 flex-col gap-3", className)}>
      <figcaption id={captionId} className="flex flex-col gap-1">
        <Heading className="text-lg text-fg">{spec.title}</Heading>
        {plot.kind === "table" && plot.reason && <span className="text-sm text-fg-muted">{plot.reason}</span>}
      </figcaption>
      {plot.kind === "pie" ? (
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
          {drawing}
          <div className="min-w-48 flex-1">
            <ChartLegend entries={legend} vertical />
          </div>
        </div>
      ) : (
        <>
          {drawing}
          <ChartLegend entries={legend} />
        </>
      )}
      {plot.kind === "table" ? (
        <DataTable id={id} data={data} caption={spec.title} />
      ) : (
        plot.kind !== "empty" && (
          <details className="group">
            <summary className="w-fit cursor-pointer rounded-[6px] text-sm text-fg-muted underline-offset-4 transition-colors duration-hover hover:text-fg hover:underline">
              <span className="group-open:hidden">Show as table</span>
              <span className="hidden group-open:inline">Hide table</span>
            </summary>
            <DataTable id={id} data={data} caption={`${spec.title}, every row`} className="mt-2" />
          </details>
        )
      )}
    </figure>
  );
}
