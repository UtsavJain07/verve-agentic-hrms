import { formatMeasure } from "@/lib/charts/format";
import { CHART_BOXES, MAX_BAR_WIDTH, SEGMENT_GAP, barPath, plotArea } from "@/lib/charts/geometry";
import { seriesColor } from "@/lib/charts/palette";
import { linearScale } from "@/lib/charts/scales";
import { valueTicks } from "@/lib/charts/ticks";
import { cn } from "@/lib/utils";

import { Baseline, BottomLabels, ValueGrid, categoryLabels } from "./axes";
import styles from "./bar-chart.module.css";
import chart from "./chart.module.css";
import { HitAreas, MAX_STAGGER, categoryBand, type DrawingProps } from "./columns";

/** Value labels sit on the bars' tips only when there are this few categories, so they never crowd. */
const LABELLED_CATEGORIES = 12;

/**
 * Columns, one per category, grouped side by side when there are several
 * measures. Each grows out of the zero line, rounded at its tip; with few
 * categories and one measure the value sits on the tip.
 */
export function BarChart({ plot, summaryId, summary, unit, size }: DrawingProps<"bar">) {
  const box = CHART_BOXES[size];
  const area = plotArea(box);
  const values = plot.series.flatMap((series) => series.values.filter((value): value is number => value !== null));
  const { domain, ticks } = valueTicks(values, { zero: true, unit });
  const y = linearScale(domain, [area.bottom, area.top]);
  const band = categoryBand(plot.categories, area);
  const count = plot.series.length;
  const barWidth = Math.min(MAX_BAR_WIDTH, (band.bandwidth - SEGMENT_GAP * (count - 1)) / count);
  const groupWidth = barWidth * count + SEGMENT_GAP * (count - 1);
  const labelled = count === 1 && plot.categories.length <= LABELLED_CATEGORIES;

  return (
    <svg role="img" aria-labelledby={summaryId} viewBox={`0 0 ${box.width} ${box.height}`} className={chart.svg} data-chart-drawing="bar">
      <title id={summaryId}>{summary}</title>
      <ValueGrid ticks={ticks} y={y} area={area} unit={unit} />
      {plot.categories.map((category, index) => {
        const center = band.center(category.key) ?? 0;
        const left = center - groupWidth / 2;
        const stagger = Math.min(index, MAX_STAGGER);
        const tip = labelled ? (plot.series[0]?.values[index] ?? null) : null;
        return (
          <g key={category.key} data-category={category.label}>
            {plot.series.map((series, position) => {
              const value = series.values[index] ?? null;
              if (value === null || value === 0) {
                return null;
              }
              const top = y.map(Math.max(0, value));
              const bottom = y.map(Math.min(0, value));
              return (
                <path
                  key={series.name}
                  d={barPath({ x: left + position * (barWidth + SEGMENT_GAP), y: top, width: barWidth, height: bottom - top }, value < 0 ? "bottom" : "top")}
                  className={cn(styles.bar, value < 0 && styles.down)}
                  style={{ "--series": seriesColor(position, series.name), "--stagger": stagger }}
                />
              );
            })}
            {tip !== null && (
              <text x={center} y={tip < 0 ? y.map(tip) + 14 : y.map(tip) - 6} textAnchor="middle" className={chart.value} style={{ "--stagger": stagger }}>
                {formatMeasure(tip, unit, { compact: true, bare: true })}
              </text>
            )}
          </g>
        );
      })}
      <Baseline y={y.map(0)} area={area} />
      <BottomLabels labels={categoryLabels(plot.categories, band)} area={area} />
      <HitAreas categories={plot.categories} series={plot.series} band={band} area={area} unit={unit} />
    </svg>
  );
}
