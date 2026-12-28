import type { MetricView, SuiteCard, TrendPoint } from "@/lib/api/types";

import { formatNumber, formatRunDate } from "./format";
import { modeLook } from "./mode";

/*
 * Each suite's headline metric over its runs, oldest first: the line the
 * trends chart draws, and the table under it. A point the fake answered is
 * kept, marked, and drawn hollow, so a plumbing check never passes for a
 * measurement.
 */

export interface TrendMark {
  runId: string;
  /** Milliseconds since 1970: where the point sits along the time axis. */
  time: number;
  /** "26 Oct 2026". */
  date: string;
  value: number;
  low: number | null;
  high: number | null;
  fakeSourced: boolean;
  /** "Live", "Replay" or "Fake-sourced". */
  modeLabel: string;
}

export interface TrendLine {
  suite: SuiteCard["suite"];
  label: string;
  /** How the values read: two decimals for rates and agreement, whole for counts. */
  kind: MetricView["kind"];
  direction: MetricView["direction"] | null;
  points: TrendMark[];
}

function markOf(point: TrendPoint): TrendMark | null {
  const time = Date.parse(point.finished_at);
  if (point.value === null || Number.isNaN(time)) {
    return null;
  }
  return {
    runId: point.run_id,
    time,
    date: formatRunDate(point.finished_at),
    value: point.value,
    low: point.low,
    high: point.high,
    fakeSourced: point.fake_sourced,
    modeLabel: modeLook(point.mode, point.fake_sourced).label,
  };
}

/** One line per suite with at least one measured run, in the cards' order. */
export function trendLines(suites: readonly SuiteCard[]): TrendLine[] {
  return suites.flatMap((card) => {
    const points = card.trend
      .map(markOf)
      .filter((mark): mark is TrendMark => mark !== null)
      .sort((a, b) => a.time - b.time);
    if (points.length === 0) {
      return [];
    }
    return [{ suite: card.suite, label: card.label, kind: card.headline?.kind ?? "proportion", direction: card.headline?.direction ?? null, points }];
  });
}

/** "0.82", or "0.82 (0.74–0.88)" with its interval: a point in a tooltip or a table cell. */
export function markValue(mark: TrendMark, kind: MetricView["kind"]): string {
  const value = formatNumber(mark.value, kind);
  return mark.low === null || mark.high === null ? value : `${value} (${formatNumber(mark.low, kind)}–${formatNumber(mark.high, kind)})`;
}

/** "Policy answers, 26 Oct 2026: 0.82 (0.74–0.88), fake-sourced": what a point's tooltip says. */
export function markTitle(line: Pick<TrendLine, "label" | "kind">, mark: TrendMark): string {
  const source = mark.fakeSourced ? ", fake-sourced: a plumbing check, not model quality" : `, ${mark.modeLabel.toLowerCase()}`;
  return `${line.label}, ${mark.date}: ${markValue(mark, line.kind)}${source}`;
}

/** Every value the chart must fit, intervals included. */
export function trendExtent(lines: readonly TrendLine[]): number[] {
  return lines.flatMap((line) => line.points.flatMap((mark) => [mark.value, mark.low, mark.high].filter((value): value is number => value !== null)));
}

/** "Trends of 4 suites: Policy answers from 0.78 on 1 Oct 2026 to 0.82 on 26 Oct 2026; …": the chart read out. */
export function trendSummary(lines: readonly TrendLine[]): string {
  if (lines.length === 0) {
    return "No runs to draw yet.";
  }
  const parts = lines.map((line) => {
    const first = line.points[0]!;
    const last = line.points[line.points.length - 1]!;
    const runs = line.points.length === 1 ? "1 run" : `${line.points.length} runs`;
    const fake = line.points.filter((mark) => mark.fakeSourced).length;
    const fakeText = fake === 0 ? "" : `, ${fake} fake-sourced`;
    return `${line.label} from ${formatNumber(first.value, line.kind)} on ${first.date} to ${formatNumber(last.value, line.kind)} on ${last.date} (${runs}${fakeText})`;
  });
  return `Headline metric of each suite over its runs: ${parts.join("; ")}.`;
}
