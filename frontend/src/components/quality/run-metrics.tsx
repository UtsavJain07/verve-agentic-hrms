import type { CategoryView, MetricView } from "@/lib/api/types";
import { DIRECTION_WORDS, METHOD_WORDS, formatCount, formatRange, formatValue, humanize } from "@/lib/quality/format";

import { Section } from "./section";

/** A judged metric's quote state, said beside its name. */
function JudgedNote({ metric }: { metric: MetricView }) {
  if (!metric.judged) {
    return null;
  }
  const text = metric.quotable === false ? "graded by the judge; not quotable" : metric.quotable === true ? "graded by the judge; quotable" : "graded by the judge";
  return <span className="block text-xs text-fg-muted">{text}</span>;
}

interface MetricsTableProps {
  metrics: readonly MetricView[];
  caption: string;
  /** Show the caption, as when the table stands on its own; otherwise it is for screen readers. */
  captionVisible?: boolean;
  testId?: string;
}

/** Metrics as a table: value, 95% interval, how it was computed, N, and which way is better, in words. */
export function MetricsTable({ metrics, caption, captionVisible = false, testId }: MetricsTableProps) {
  return (
    <div role="group" aria-label={caption} tabIndex={0} className="max-w-full overflow-x-auto rounded-tile border border-grout-strong bg-surface-1">
      <table className="w-full border-collapse text-sm" data-testid={testId}>
        <caption className={captionVisible ? "px-3 pt-2.5 pb-1 text-left text-sm text-fg-muted" : "sr-only"}>{caption}</caption>
        <thead className="bg-surface-2">
          <tr>
            {["Metric", "Value", "95% CI", "Method", "N", "Better"].map((name, index) => (
              <th
                key={name}
                scope="col"
                className={`border-b border-grout-strong px-3 py-2 font-medium whitespace-nowrap text-fg ${index === 1 || index === 2 || index === 4 ? "text-right" : "text-left"}`}
              >
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {metrics.length === 0 ? (
            <tr>
              <td colSpan={6} className="px-3 py-3 text-fg-muted">
                No metrics.
              </td>
            </tr>
          ) : (
            metrics.map((metric) => (
              <tr key={metric.name} className="border-b border-grout last:border-b-0" data-metric={metric.name}>
                <th scope="row" className="px-3 py-2 text-left font-normal text-fg">
                  {metric.label}
                  <span className="block font-mono text-xs text-fg-muted">{metric.name}</span>
                  <JudgedNote metric={metric} />
                  {metric.note && <span className="block text-xs text-fg-muted">{metric.note}</span>}
                </th>
                <td className="px-3 py-2 text-right whitespace-nowrap text-fg tabular-nums" data-value={metric.value ?? ""}>
                  {formatValue(metric)}
                </td>
                <td className="px-3 py-2 text-right whitespace-nowrap text-fg tabular-nums">{formatRange(metric) ?? "–"}</td>
                <td className="px-3 py-2 whitespace-nowrap text-fg">{METHOD_WORDS[metric.method]}</td>
                <td className="px-3 py-2 text-right text-fg tabular-nums">{formatCount(metric.n)}</td>
                <td className="px-3 py-2 whitespace-nowrap text-fg">{DIRECTION_WORDS[metric.direction]}</td>
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}

/** Every metric of the run. */
export function RunMetrics({ metrics }: { metrics: readonly MetricView[] }) {
  return (
    <Section id="run-metrics" title="Metrics" description="Each metric with its 95% interval, how the interval was computed, how many observations it rests on, and which way is better.">
      <MetricsTable metrics={metrics} caption="Every metric of this run" testId="run-metrics" />
    </Section>
  );
}

/** The metrics by category, each category folded away until opened. */
export function RunCategories({ categories }: { categories: readonly CategoryView[] }) {
  if (categories.length === 0) {
    return null;
  }
  return (
    <Section id="run-categories" title="By category" description="The same metrics over each category of items.">
      <ul className="flex flex-col gap-2" data-testid="run-categories">
        {categories.map((category) => (
          <li key={category.category} className="rounded-tile border border-grout bg-surface-1">
            <details className="group" data-category={category.category}>
              <summary className="flex min-h-12 cursor-pointer list-none flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2.5 [&::-webkit-details-marker]:hidden">
                <span className="text-md font-medium text-fg">{humanize(category.category)}</span>
                <span className="text-sm text-fg-muted tabular-nums">N = {formatCount(category.n)}</span>
                <span className="ml-auto text-sm text-fg-muted group-open:hidden">Show metrics</span>
                <span className="ml-auto hidden text-sm text-fg-muted group-open:inline">Hide metrics</span>
              </summary>
              <div className="border-t border-grout p-3">
                <MetricsTable metrics={category.metrics} caption={`Metrics for ${humanize(category.category)}`} />
              </div>
            </details>
          </li>
        ))}
      </ul>
    </Section>
  );
}
