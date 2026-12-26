import { stackAt } from "@/lib/charts/data";
import { CHART_BOXES, MAX_BAR_WIDTH, SEGMENT_GAP, barPath, plotArea } from "@/lib/charts/geometry";
import { seriesColor } from "@/lib/charts/palette";
import { linearScale } from "@/lib/charts/scales";
import { valueTicks } from "@/lib/charts/ticks";

import { Baseline, BottomLabels, ValueGrid, categoryLabels } from "./axes";
import styles from "./bar-chart.module.css";
import chart from "./chart.module.css";
import { HitAreas, MAX_STAGGER, categoryBand, type DrawingProps } from "./columns";

/** A stacked column may be a little wider than a single bar: it carries several values. */
const MAX_STACK_WIDTH = MAX_BAR_WIDTH * 1.5;

/**
 * One column per category, split into a segment per series and stacked from
 * the zero line, a thin gap between segments and the top one rounded. The
 * column grows as one. Negative values are left out of the stack (the table
 * keeps them).
 */
export function StackedBarChart({ plot, summaryId, summary, unit, size }: DrawingProps<"stacked_bar">) {
  const box = CHART_BOXES[size];
  const area = plotArea(box);
  const stacks = plot.categories.map((_, index) => stackAt(plot.series, index));
  const totals = stacks.map((parts) => parts[parts.length - 1]?.to ?? 0);
  const { domain, ticks } = valueTicks(totals, { zero: true, unit });
  const y = linearScale(domain, [area.bottom, area.top]);
  const band = categoryBand(plot.categories, area);
  const width = Math.min(MAX_STACK_WIDTH, band.bandwidth);

  return (
    <svg role="img" aria-labelledby={summaryId} viewBox={`0 0 ${box.width} ${box.height}`} className={chart.svg} data-chart-drawing="stacked_bar">
      <title id={summaryId}>{summary}</title>
      <ValueGrid ticks={ticks} y={y} area={area} unit={unit} />
      {plot.categories.map((category, index) => {
        const x = (band.center(category.key) ?? 0) - width / 2;
        const parts = stacks[index] ?? [];
        return (
          <g key={category.key} data-category={category.label} className={styles.bar} style={{ "--stagger": Math.min(index, MAX_STAGGER) }}>
            {parts.map((part, order) => {
              const last = order === parts.length - 1;
              const bottom = y.map(part.from);
              // A thin gap above each segment but the top one separates the touching colours.
              const top = y.map(part.to) + (last ? 0 : SEGMENT_GAP);
              if (bottom - top <= 0.5) {
                return null;
              }
              return (
                <path
                  key={part.name}
                  d={barPath({ x, y: top, width, height: bottom - top }, last ? "top" : "none")}
                  className={styles.segment}
                  style={{ "--series": seriesColor(part.position, part.name) }}
                />
              );
            })}
          </g>
        );
      })}
      <Baseline y={y.map(0)} area={area} />
      <BottomLabels labels={categoryLabels(plot.categories, band)} area={area} />
      <HitAreas categories={plot.categories} series={plot.series} band={band} area={area} unit={unit} />
    </svg>
  );
}
