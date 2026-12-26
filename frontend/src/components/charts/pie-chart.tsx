import { formatMeasure } from "@/lib/charts/format";
import { RING, ringArcs } from "@/lib/charts/geometry";
import { seriesColor } from "@/lib/charts/palette";
import { cn } from "@/lib/utils";

import chart from "./chart.module.css";
import type { DrawingProps } from "./columns";
import styles from "./pie-chart.module.css";

/** One sweep round the whole ring takes the hero duration, as the other first-view animations do. */
const SWEEP_MS = 900;

const PERCENT = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

/**
 * Shares of a whole as a ring of arcs, one per slice (each a dash of a
 * circle whose path length is 100), with the total in the middle. The legend
 * beside it names each slice with its value and share.
 */
export function PieChart({ plot, summaryId, summary, unit, size }: DrawingProps<"pie">) {
  const center = RING.size / 2;
  const arcs = ringArcs(plot.slices.map((slice) => slice.value));
  const total = plot.slices.reduce((sum, slice) => sum + slice.value, 0);

  return (
    <svg
      role="img"
      aria-labelledby={summaryId}
      viewBox={`0 0 ${RING.size} ${RING.size}`}
      className={cn(chart.svg, size === "wide" ? "max-w-52" : "max-w-40")}
      data-chart-drawing="pie"
    >
      <title id={summaryId}>{summary}</title>
      <g transform={`rotate(-90 ${center} ${center})`} strokeWidth={RING.stroke}>
        <circle cx={center} cy={center} r={RING.radius} className={styles.track} />
        {plot.slices.map((slice, index) => {
          const arc = arcs[index];
          if (arc === undefined || arc.length <= 0) {
            return null;
          }
          return (
            <circle
              key={slice.label}
              cx={center}
              cy={center}
              r={RING.radius}
              pathLength={100}
              strokeDasharray={`${arc.length} ${100 - arc.length}`}
              strokeDashoffset={-arc.start}
              className={styles.slice}
              style={{
                "--series": seriesColor(index, slice.label),
                "--delay": `${Math.round((arc.start / 100) * SWEEP_MS)}ms`,
                "--duration": `${Math.max(1, Math.round((arc.length / 100) * SWEEP_MS))}ms`,
              }}
            >
              <title>{`${slice.label}: ${formatMeasure(slice.value, unit)} (${PERCENT.format((slice.value / total) * 100)}%)`}</title>
            </circle>
          );
        })}
      </g>
      <text x={center} y={center} textAnchor="middle" dominantBaseline="middle" className={styles.total}>
        {formatMeasure(total, unit, { compact: true, bare: true })}
      </text>
      <text x={center} y={center + 13} textAnchor="middle" className={styles.caption}>
        Total
      </text>
    </svg>
  );
}
