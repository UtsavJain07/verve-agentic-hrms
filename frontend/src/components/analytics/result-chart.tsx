import { CircleSlash } from "lucide-react";

import { ChartView } from "@/components/charts/chart-view";
import { asSentence, type AnalyticsResult } from "@/lib/analytics/answers";
import type { ChartSize } from "@/lib/charts/geometry";
import type { ChartSpec } from "@/lib/charts/spec";

interface ResultChartProps {
  /** Unique on the page: the chart's ids are made from it. */
  id: string;
  /** The title the API gave the dashboard or pin; it names the chart. */
  title: string;
  chart: ChartSpec;
  /** The rows, run for the viewer just now; null when they could not be. */
  result: AnalyticsResult | null;
  /** Why there are no rows, in the API's words, such as "no longer available". */
  problem: string | null;
  size?: ChartSize;
  headingLevel: 2 | 3;
}

/**
 * A saved query's chart as it reads today: a dashboard tile or a pin, run
 * again for the viewer on every view. When it could not be run, the title
 * stays and the reason takes the chart's place.
 */
export function ResultChart({ id, title, chart, result, problem, size = "tile", headingLevel }: ResultChartProps) {
  if (result === null || problem !== null) {
    const Heading = headingLevel === 2 ? "h2" : "h3";
    return (
      <div data-testid="chart-unavailable" className="flex flex-col gap-2">
        <Heading className="text-lg text-fg">{title}</Heading>
        <p className="flex items-start gap-2 text-md text-fg-muted">
          <CircleSlash aria-hidden className="mt-0.5 size-4 shrink-0" />
          {asSentence(problem ?? "not available right now")}
        </p>
      </div>
    );
  }
  return <ChartView id={id} spec={{ ...chart, title }} columns={result.columns} rows={result.rows} size={size} headingLevel={headingLevel} />;
}
