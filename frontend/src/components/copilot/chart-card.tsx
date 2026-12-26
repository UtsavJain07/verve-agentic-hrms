"use client";

import { useId } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { ArrowUpRight } from "lucide-react";

import { askHref } from "@/lib/analytics/answers";
import { rowCountText } from "@/lib/charts/format";
import type { RunChart } from "@/lib/copilot/events";

function ChartPlaceholder() {
  return (
    <div role="status" data-testid="chart-card-placeholder" className="aspect-[2/1] w-full rounded-tile border border-dashed border-grout bg-surface-1/60">
      <span className="sr-only">Loading the chart</span>
    </div>
  );
}

/*
 * The charts and the SQL view are chunks of their own, loaded only when a
 * turn holds a chart; the placeholder keeps the chart's space meanwhile.
 */
const ChartView = dynamic(() => import("@/components/charts/chart-view").then((chunk) => chunk.ChartView), {
  ssr: false,
  loading: ChartPlaceholder,
});
const SqlView = dynamic(() => import("@/components/analytics/sql-view").then((chunk) => chunk.SqlView), { ssr: false });

/** "200 of 1,250 rows" when Vera was sent fewer rows than the answer had. */
function rowsText(chart: RunChart): string {
  return chart.rows.length < chart.row_count ? `${chart.rows.length} of ${rowCountText(chart.row_count)}` : rowCountText(chart.row_count);
}

/**
 * One chart an analytics task drew in a Vera turn: its title and drawing,
 * the SQL behind it, and a way to ask the same question in Analytics, where
 * it can be pinned.
 */
function ChartCard({ chart }: { chart: RunChart }) {
  const id = useId();
  return (
    <li data-testid="chart-card" data-task={chart.task_id} className="flex flex-col gap-3 rounded-card border border-grout bg-surface-1 p-4">
      <ChartView id={`vera-chart-${id}`} spec={chart.chart} columns={chart.columns} rows={chart.rows} headingLevel={4} />
      <p className="text-sm text-fg-muted">{rowsText(chart)}</p>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <SqlView sql={chart.sql} className="min-w-0 flex-1" />
        {/* Named in full on the link itself: the flex layout would put a space before the colon. */}
        <Link
          href={askHref(chart.question)}
          aria-label={`Open in Analytics: ${chart.chart.title}`}
          className="inline-flex items-center gap-1 self-start text-sm text-fg-muted underline-offset-4 transition-colors duration-hover hover:text-fg hover:underline"
        >
          Open in Analytics
          <ArrowUpRight aria-hidden className="size-3.5" />
        </Link>
      </div>
    </li>
  );
}

/** The charts of a Vera turn, one card per analytics task, before the answer that explains them. */
export function ChartCards({ charts }: { charts: readonly RunChart[] }) {
  return (
    <ul aria-label="Charts in this answer" data-testid="chart-cards" className="flex flex-col gap-3">
      {charts.map((chart) => (
        <ChartCard key={chart.task_id} chart={chart} />
      ))}
    </ul>
  );
}
