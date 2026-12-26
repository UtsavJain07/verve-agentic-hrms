import type { LineSeries } from "@/lib/charts/data";
import { formatDateTick, formatMeasure, formatNumber } from "@/lib/charts/format";
import { CHART_BOXES, areaPath, linePath, plotArea, type PlotArea } from "@/lib/charts/geometry";
import { seriesColor } from "@/lib/charts/palette";
import { linearScale, round2, timeScale, type LinearScale } from "@/lib/charts/scales";
import { niceTicks, timeTicks, valueTicks } from "@/lib/charts/ticks";

import { BottomLabels, ValueGrid, type AxisLabel } from "./axes";
import chart from "./chart.module.css";
import type { DrawingProps } from "./columns";
import styles from "./line-chart.module.css";

/** Room kept inside the plot's ends, so the first and last dots are not cut by the edge. */
const INSET = 8;
/** Past this many x positions the tooltips are left to the table: their targets would be slivers. */
const MAX_TARGETS = 120;
/** At most this many labels along x. */
const X_TICKS = { tile: 5, wide: 7 } as const;

/** The x axis's labels: dates on firsts of months or on days, or round numbers. */
function xLabels(plot: DrawingProps<"line" | "area">["plot"], x: LinearScale, maxTicks: number): AxisLabel[] {
  const [start, end] = x.domain;
  if (plot.axis === "date") {
    return timeTicks(start, end, plot.grain, maxTicks).map((time, index) => {
      const text = formatDateTick(time, plot.grain, index === 0);
      return { key: String(time), x: x.map(time), text, full: text };
    });
  }
  return niceTicks(start, end, { count: maxTicks })
    .ticks.filter((tick) => tick >= start && tick <= end)
    .map((tick) => ({ key: String(tick), x: x.map(tick), text: formatNumber(tick), full: formatNumber(tick) }));
}

interface PointTargetsProps {
  series: readonly LineSeries[];
  x: LinearScale;
  area: PlotArea;
  unit: string | null | undefined;
}

/** One target per x position, reaching halfway to its neighbours, whose tooltip lists every series there. */
function PointTargets({ series, x, area, unit }: PointTargetsProps) {
  const positions = [...new Set(series.flatMap((line) => line.points.map((point) => point.x)))].sort((a, b) => a - b);
  if (positions.length > MAX_TARGETS) {
    return null;
  }
  return positions.map((position, index) => {
    const left = index === 0 ? area.left : (x.map(positions[index - 1]!) + x.map(position)) / 2;
    const right = index === positions.length - 1 ? area.right : (x.map(position) + x.map(positions[index + 1]!)) / 2;
    const found = series.flatMap((line) => {
      const point = line.points.find((candidate) => candidate.x === position);
      return point === undefined ? [] : [{ name: line.name, point }];
    });
    const label = found[0]?.point.label ?? "";
    const values = found.map((entry) => (series.length === 1 ? formatMeasure(entry.point.y, unit) : `${entry.name} ${formatMeasure(entry.point.y, unit)}`));
    return (
      <rect key={position} x={round2(left)} y={area.top} width={round2(Math.max(0, right - left))} height={area.bottom - area.top} className={chart.hit}>
        <title>{`${label}: ${values.join(", ")}`}</title>
      </rect>
    );
  });
}

/**
 * A line per series over dates or numbers, each drawing itself in from the
 * left and ending in a dot; an area chart also washes the space under each
 * line, from the zero line.
 */
export function LineChart({ plot, summaryId, summary, unit, size }: DrawingProps<"line" | "area">) {
  const box = CHART_BOXES[size];
  const area = plotArea(box);
  const xs = plot.series.flatMap((line) => line.points.map((point) => point.x));
  const ys = plot.series.flatMap((line) => line.points.map((point) => point.y));
  const filled = plot.kind === "area";
  const { domain, ticks } = valueTicks(ys, { zero: filled, unit });
  const y = linearScale(domain, [area.bottom, area.top]);
  const xRange = [area.left + INSET, area.right - INSET] as const;
  const xDomain = [Math.min(...xs), Math.max(...xs)] as const;
  const x = plot.axis === "date" ? timeScale(xDomain, xRange) : linearScale(xDomain, xRange);
  const baseline = y.map(Math.max(domain[0], Math.min(0, domain[1])));

  return (
    <svg role="img" aria-labelledby={summaryId} viewBox={`0 0 ${box.width} ${box.height}`} className={chart.svg} data-chart-drawing={plot.kind}>
      <title id={summaryId}>{summary}</title>
      <ValueGrid ticks={ticks} y={y} area={area} unit={unit} />
      {plot.series.map((line, index) => {
        const points = line.points.map((point) => ({ x: x.map(point.x), y: y.map(point.y) }));
        const last = points[points.length - 1];
        const style = { "--series": seriesColor(index, line.name), "--stagger": index };
        return (
          <g key={line.name} data-series={line.name}>
            {filled && <path d={areaPath(points, baseline)} className={styles.area} style={style} />}
            <path d={linePath(points)} pathLength={1} className={styles.line} style={style} />
            {last && <circle cx={last.x} cy={last.y} r={4} className={styles.dot} style={style} />}
          </g>
        );
      })}
      <BottomLabels labels={xLabels(plot, x, X_TICKS[size])} area={area} />
      <PointTargets series={plot.series} x={x} area={area} unit={unit} />
    </svg>
  );
}
