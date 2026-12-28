import { BottomLabels, ValueGrid, type AxisLabel } from "@/components/charts/axes";
import chart from "@/components/charts/chart.module.css";
import { ChartLegend } from "@/components/charts/chart-legend";
import { formatDateTick } from "@/lib/charts/format";
import { CHART_BOXES, linePath, plotArea } from "@/lib/charts/geometry";
import { seriesColor } from "@/lib/charts/palette";
import { linearScale, round2, timeScale, type LinearScale } from "@/lib/charts/scales";
import { niceTicks, timeTicks, valueTicks } from "@/lib/charts/ticks";
import { markTitle, trendExtent, trendSummary, type TrendLine } from "@/lib/quality/trends";

import styles from "./trends-chart.module.css";

/** Room inside the plot's ends, so the first and last points are not cut by the edge. */
const INSET = 14;
/** At most this many dates along the bottom. */
const MAX_DATE_TICKS = 7;
/** The half-width of an interval bar's caps. */
const CAP = 4;

/** Rates and agreement between 0 and 1 are drawn on the whole 0 to 1 scale; anything else on its own range. */
function valueAxis(values: readonly number[]) {
  if (values.length > 0 && values.every((value) => value >= 0 && value <= 1)) {
    return niceTicks(0, 1, { count: 5 });
  }
  return valueTicks(values, { zero: false, count: 5 });
}

function dateLabels(x: LinearScale): AxisLabel[] {
  const [start, end] = x.domain;
  return timeTicks(start, end, "day", MAX_DATE_TICKS).map((time, index) => {
    const text = formatDateTick(time, "day", index === 0);
    return { key: String(time), x: x.map(time), text, full: text };
  });
}

/** The key to the two kinds of point, so hollow never has to be guessed. */
function PointKey() {
  return (
    <ul aria-label="Points" className="flex flex-wrap gap-x-5 gap-y-1.5 text-sm text-fg">
      <li className="flex items-center gap-2">
        <svg aria-hidden viewBox="0 0 12 12" className="size-3">
          <circle cx="6" cy="6" r="4.5" className={styles.swatch} />
        </svg>
        Measured on the models&apos; own answers
      </li>
      <li className="flex items-center gap-2">
        <svg aria-hidden viewBox="0 0 12 12" className="size-3">
          <circle cx="6" cy="6" r="4" className={styles.swatchHollow} />
        </svg>
        Fake-sourced: a plumbing check, not model quality
      </li>
    </ul>
  );
}

/**
 * Every suite's headline metric over its runs: a line per suite, each run a
 * point with its 95% interval as a bar, fake-sourced runs hollow. The
 * legend names each suite's colour and the two kinds of point; each point's
 * tooltip gives its value, interval and source; the page's table below has
 * every number.
 */
export default function TrendsChart({ lines }: { lines: TrendLine[] }) {
  const box = CHART_BOXES.wide;
  const area = plotArea(box);
  const times = lines.flatMap((line) => line.points.map((mark) => mark.time));
  const { domain, ticks } = valueAxis(trendExtent(lines));
  const y = linearScale(domain, [area.bottom, area.top]);
  const x = timeScale([Math.min(...times), Math.max(...times)], [area.left + INSET, area.right - INSET]);
  const legend = lines.map((line, index) => ({
    name: line.direction === "lower" ? `${line.label} (lower is better)` : line.label,
    color: seriesColor(index, line.label),
  }));

  return (
    <figure aria-labelledby="trends-chart-caption" className="flex min-w-0 flex-col gap-3" data-testid="trends-chart">
      <figcaption id="trends-chart-caption" className="sr-only">
        Headline metric of each suite over its runs
      </figcaption>
      <svg role="img" aria-labelledby="trends-chart-summary" viewBox={`0 0 ${box.width} ${box.height}`} className={chart.svg}>
        <title id="trends-chart-summary">{trendSummary(lines)}</title>
        <ValueGrid ticks={ticks} y={y} area={area} unit={null} />
        {lines.map((line, index) => {
          const style = { "--series": seriesColor(index, line.label), "--stagger": index };
          const positions = line.points.map((mark) => ({ x: x.map(mark.time), y: y.map(mark.value) }));
          return (
            <g key={line.suite} data-series={line.suite} style={style}>
              {positions.length > 1 && <path d={linePath(positions)} pathLength={1} className={styles.line} />}
              {line.points.map((mark, at) => {
                const cx = positions[at]!.x;
                const top = mark.high === null ? null : y.map(mark.high);
                const bottom = mark.low === null ? null : y.map(mark.low);
                return (
                  <g key={mark.runId} data-run-id={mark.runId} data-fake-sourced={mark.fakeSourced ? "true" : "false"}>
                    <title>{markTitle(line, mark)}</title>
                    {top !== null && bottom !== null && (
                      <path
                        d={`M${round2(cx)} ${round2(bottom)}V${round2(top)}M${round2(cx - CAP)} ${round2(top)}H${round2(cx + CAP)}M${round2(cx - CAP)} ${round2(bottom)}H${round2(cx + CAP)}`}
                        className={styles.interval}
                      />
                    )}
                    <circle cx={cx} cy={positions[at]!.y} r={10} className={styles.target} />
                    <circle cx={cx} cy={positions[at]!.y} r={4.5} className={mark.fakeSourced ? `${styles.point} ${styles.hollow}` : styles.point} />
                  </g>
                );
              })}
            </g>
          );
        })}
        <BottomLabels labels={dateLabels(x)} area={area} />
      </svg>
      <ChartLegend entries={legend} />
      <PointKey />
    </figure>
  );
}
