import type { Plot } from "./data";
import { formatMeasure } from "./format";
import { CHART_TYPE_WORDS } from "./spec";

/*
 * What a chart shows, in a sentence: the name screen readers give its
 * drawing. Short charts are read out value by value; longer ones by their
 * range, and the table beside every chart holds each value.
 */

/** Charts with at most this many values are read out in full. */
const SPOKEN_VALUES = 12;

const PERCENT = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

function listed(parts: readonly string[]): string {
  if (parts.length <= SPOKEN_VALUES) {
    return parts.join(", ");
  }
  return `${parts.slice(0, SPOKEN_VALUES).join(", ")} and ${parts.length - SPOKEN_VALUES} more`;
}

function seriesNames(names: readonly string[]): string {
  return names.length === 1 ? names[0]! : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** The plot in one or two sentences, with `title` and its values in `unit`. */
export function summarise(plot: Plot, title: string, unit: string | null | undefined): string {
  const value = (amount: number) => formatMeasure(amount, unit);
  switch (plot.kind) {
    case "kpi":
      return `${title}: ${plot.value === null ? "no value" : value(plot.value)}.`;
    case "bar":
    case "stacked_bar": {
      const kind = CHART_TYPE_WORDS[plot.kind];
      if (plot.series.length === 1) {
        const [only] = plot.series;
        const parts = plot.categories.map((category, index) => `${category.label} ${only?.values[index] == null ? "no value" : value(only.values[index]!)}`);
        return `${kind}, ${title}, by ${plot.xLabel.toLowerCase()}: ${listed(parts)}.`;
      }
      const names = plot.series.map((series) => series.name);
      const values = plot.series.flatMap((series) => series.values.filter((amount): amount is number => amount !== null));
      const range = values.length > 0 ? ` Values run from ${value(Math.min(...values))} to ${value(Math.max(...values))}.` : "";
      return `${kind}, ${title}, by ${plot.xLabel.toLowerCase()} for ${plot.categories.length} ${plot.categories.length === 1 ? "value" : "values"}, split into ${seriesNames(names)}.${range}`;
    }
    case "line":
    case "area": {
      const kind = CHART_TYPE_WORDS[plot.kind];
      const lines = plot.series.map((series) => {
        const first = series.points[0];
        const last = series.points[series.points.length - 1];
        if (first === undefined || last === undefined) {
          return `${series.name}: no values`;
        }
        const highest = series.points.reduce((best, point) => (point.y > best.y ? point : best), first);
        return `${series.name} from ${value(first.y)} in ${first.label} to ${value(last.y)} in ${last.label}, highest ${value(highest.y)} in ${highest.label}`;
      });
      return `${kind}, ${title}: ${lines.join("; ")}.`;
    }
    case "pie": {
      const total = plot.slices.reduce((sum, slice) => sum + slice.value, 0);
      const parts = plot.slices.map((slice) => `${slice.label} ${value(slice.value)} (${PERCENT.format(total === 0 ? 0 : (slice.value / total) * 100)}%)`);
      return `${CHART_TYPE_WORDS.pie}, ${title}: ${listed(parts)}.`;
    }
    case "empty":
      return `${title}: no rows to show.`;
    case "table":
      return `${title}, as a table.`;
  }
}
