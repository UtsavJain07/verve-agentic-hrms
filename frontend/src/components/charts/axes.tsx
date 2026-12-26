import type { Category } from "@/lib/charts/data";
import { formatMeasure } from "@/lib/charts/format";
import { CHARACTER_WIDTH, charactersIn, labelInterval, truncateLabel, type PlotArea } from "@/lib/charts/geometry";
import type { BandScale, LinearScale } from "@/lib/charts/scales";

import styles from "./chart.module.css";

/** Values from here up are shortened on an axis (12.5K), as smaller ones read fine in full. */
const COMPACT_FROM = 10_000;

/** A value axis's label: the unit's sign, shortened when the axis reaches ten thousand. */
export function tickText(value: number, ticks: readonly number[], unit: string | null | undefined): string {
  const largest = Math.max(...ticks.map((tick) => Math.abs(tick)));
  return formatMeasure(value, unit, { compact: largest >= COMPACT_FROM, bare: true });
}

interface ValueGridProps {
  ticks: readonly number[];
  y: LinearScale;
  area: PlotArea;
  unit: string | null | undefined;
}

/** Hairline gridlines at the value ticks, each labelled at the left. */
export function ValueGrid({ ticks, y, area, unit }: ValueGridProps) {
  return (
    <g aria-hidden>
      {ticks.map((tick) => {
        const position = y.map(tick);
        return (
          <g key={tick}>
            <line x1={area.left} x2={area.right} y1={position} y2={position} className={styles.grid} />
            <text x={area.left - 8} y={position} textAnchor="end" dominantBaseline="middle" className={styles.tick}>
              {tickText(tick, ticks, unit)}
            </text>
          </g>
        );
      })}
    </g>
  );
}

/** The line every bar stands on (the zero line). */
export function Baseline({ y, area }: { y: number; area: PlotArea }) {
  return <line aria-hidden x1={area.left} x2={area.right} y1={y} y2={y} className={styles.baseline} />;
}

export interface AxisLabel {
  key: string;
  x: number;
  text: string;
  /** The label in full, for its tooltip, when `text` is cut short. */
  full: string;
}

/** A label never gets less room than this many characters: below it, labels are skipped instead. */
const MIN_LABEL_CHARACTERS = 5;

/**
 * The labels of a band axis: each cut to fit its slot, and when slots are too
 * narrow even for a short label, only every few of them (the table has all).
 */
export function categoryLabels(categories: readonly Category[], band: BandScale): AxisLabel[] {
  const interval = labelInterval(band.step, MIN_LABEL_CHARACTERS * CHARACTER_WIDTH);
  const room = charactersIn(band.step * interval - 4);
  return categories.flatMap((category, index) => {
    const x = band.center(category.key);
    if (x === null || index % interval !== 0) {
      return [];
    }
    return [{ key: category.key, x, text: truncateLabel(category.label, room), full: category.label }];
  });
}

/** The category or date labels under the plot, centred on their positions. */
export function BottomLabels({ labels, area }: { labels: readonly AxisLabel[]; area: PlotArea }) {
  return (
    <g aria-hidden>
      {labels.map((label) => (
        <text key={label.key} x={label.x} y={area.bottom + 18} textAnchor="middle" className={styles.tick}>
          {label.text !== label.full && <title>{label.full}</title>}
          {label.text}
        </text>
      ))}
    </g>
  );
}
