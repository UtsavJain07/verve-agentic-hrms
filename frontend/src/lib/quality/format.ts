import type { MetricView } from "@/lib/api/types";

/*
 * How the Quality pages write a measured number: the value with its 95%
 * interval ("0.82 (95% CI 0.74–0.88)"), the method behind the interval, the
 * sample size and which direction is better, all in words. Proportions,
 * means and agreement (κ) keep two decimals, so 0.80 and 0.8 never read as
 * different measurements; counts are whole, durations in milliseconds.
 */

/** What a metric reads as when nothing could be measured. */
export const NOT_MEASURED = "Not measured";

const COUNT = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
const PERCENT = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

/** A metric as far as formatting needs it. */
export type Measured = Pick<MetricView, "kind" | "value" | "low" | "high" | "method">;

/** One number of a metric in its kind: "0.82", "1,204", "820 ms". */
export function formatNumber(value: number, kind: MetricView["kind"]): string {
  switch (kind) {
    case "count":
      return COUNT.format(value);
    case "duration_ms":
      return `${COUNT.format(value)} ms`;
    case "proportion":
    case "mean":
    case "kappa":
      return value.toFixed(2);
  }
}

/** Whether the metric comes with an interval worth printing. */
export function hasInterval(metric: Measured): metric is Measured & { low: number; high: number } {
  return metric.method !== "none" && metric.low !== null && metric.high !== null;
}

/** "0.74–0.88", or null without an interval. */
export function formatRange(metric: Measured): string | null {
  return hasInterval(metric) ? `${formatNumber(metric.low, metric.kind)}–${formatNumber(metric.high, metric.kind)}` : null;
}

/** "95% CI 0.74–0.88", or null without an interval. */
export function formatInterval(metric: Measured): string | null {
  const range = formatRange(metric);
  return range === null ? null : `95% CI ${range}`;
}

/** The value alone: "0.82", or "Not measured". */
export function formatValue(metric: Measured): string {
  return metric.value === null ? NOT_MEASURED : formatNumber(metric.value, metric.kind);
}

/** The headline form: "0.82 (95% CI 0.74–0.88)", the value alone without an interval, or "Not measured". */
export function formatMeasurement(metric: Measured): string {
  if (metric.value === null) {
    return NOT_MEASURED;
  }
  const interval = formatInterval(metric);
  return interval === null ? formatValue(metric) : `${formatValue(metric)} (${interval})`;
}

/** A rate as a whole percentage: 0.05 → "5%", a sliver → "<1%". */
export function formatPercent(share: number): string {
  const percent = share * 100;
  return percent > 0 && percent < 1 ? "<1%" : `${PERCENT.format(percent)}%`;
}

export const DIRECTION_WORDS: Record<MetricView["direction"], string> = {
  higher: "higher is better",
  lower: "lower is better",
};

export const METHOD_WORDS: Record<MetricView["method"], string> = {
  wilson: "Wilson",
  bootstrap: "Bootstrap",
  exact: "Exact",
  none: "None",
};

/** A change in score with its sign: "+0.03", "−0.12", or "0.00" when it rounds to nothing. */
export function formatDelta(value: number): string {
  const text = Math.abs(value).toFixed(2);
  if (Number(text) === 0) {
    return "0.00";
  }
  return `${value > 0 ? "+" : "−"}${text}`;
}

/** "N = 120". */
export function formatN(n: number): string {
  return `N = ${COUNT.format(n)}`;
}

/** 1204 → "1,204". */
export function formatCount(value: number): string {
  return COUNT.format(value);
}

/** "horizontal_access" → "Horizontal access": a name from a report in words. */
export function humanize(name: string): string {
  const words = name.replace(/[_.]+/g, " ").replace(/\s+/g, " ").trim();
  return words.length === 0 ? name : `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}

/** "Tool results" → "tool results", but "MCP responses" stays: for a label in the middle of a sentence. */
export function lowerFirst(label: string): string {
  const second = label.charAt(1);
  return second !== "" && second === second.toUpperCase() && second !== second.toLowerCase() ? label : `${label.charAt(0).toLowerCase()}${label.slice(1)}`;
}

const DAY = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

/** "26 Oct 2026": the UTC day of an instant or a date, or the text as it came when it is neither. */
export function formatRunDate(iso: string): string {
  const time = Date.parse(/^\d{4}-\d{2}-\d{2}$/.test(iso) ? `${iso}T00:00:00Z` : iso);
  return Number.isNaN(time) ? iso : DAY.format(time);
}

/** "retrieval_miss:policy-012" → "Retrieval miss: policy-012": the grader's reason code, then its ids. */
export function failureText(failure: string | null): string {
  if (failure === null || failure === "") {
    return "No reason given";
  }
  const split = failure.indexOf(":");
  if (split === -1) {
    return humanize(failure);
  }
  const rest = failure.slice(split + 1).trim();
  return rest === "" ? humanize(failure.slice(0, split)) : `${humanize(failure.slice(0, split))}: ${rest}`;
}
