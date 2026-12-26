import type { Category, Plot, Series } from "@/lib/charts/data";
import { formatMeasure } from "@/lib/charts/format";
import type { ChartSize, PlotArea } from "@/lib/charts/geometry";
import { bandScale, round2, type BandScale } from "@/lib/charts/scales";

import chart from "./chart.module.css";

/*
 * What the column charts (bars and stacked bars) share: their props, the
 * band of slots along x, and the invisible full-height targets that give each
 * category its tooltip.
 */

/** The latest a column starts growing, however many there are. */
export const MAX_STAGGER = 15;

export interface DrawingProps<Kind extends Plot["kind"]> {
  plot: Extract<Plot, { kind: Kind }>;
  /** The id of the summary that names the drawing. */
  summaryId: string;
  summary: string;
  unit: string | null | undefined;
  size: ChartSize;
}

/** One slot per category across the plot. */
export function categoryBand(categories: readonly Category[], area: PlotArea): BandScale {
  return bandScale(
    categories.map((category) => category.key),
    [area.left, area.right],
  );
}

/** "Engineering: 1" or, for several series, "Apr 2026: Gross ₹12.5L, Employer ₹1.2L". */
export function categoryTitle(category: Category, series: readonly Series[], index: number, unit: string | null | undefined): string {
  const entries = series.map((one) => {
    const value = one.values[index] ?? null;
    return { name: one.name, text: value === null ? "no value" : formatMeasure(value, unit) };
  });
  if (entries.length === 1) {
    return `${category.label}: ${entries[0]?.text}`;
  }
  return `${category.label}: ${entries.map((entry) => `${entry.name} ${entry.text}`).join(", ")}`;
}

interface HitAreasProps {
  categories: readonly Category[];
  series: readonly Series[];
  band: BandScale;
  area: PlotArea;
  unit: string | null | undefined;
}

/** A full-height target per category, drawn last, so hovering anywhere in its column shows its values. */
export function HitAreas({ categories, series, band, area, unit }: HitAreasProps) {
  const air = (band.step - band.bandwidth) / 2;
  return categories.map((category, index) => (
    <rect key={category.key} x={round2((band.start(category.key) ?? 0) - air)} y={area.top} width={band.step} height={area.bottom - area.top} className={chart.hit}>
      <title>{categoryTitle(category, series, index, unit)}</title>
    </rect>
  ));
}
