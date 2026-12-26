import { round2 } from "./scales";

/*
 * The shapes charts are drawn with, in SVG units. A chart's box has a fixed
 * size and scales with its container, text included, so a chart reads the
 * same in a small tile and on a wide page.
 */

export interface ChartBox {
  width: number;
  height: number;
  /** Room for the value labels above the bars. */
  top: number;
  right: number;
  /** Room for the category or date labels. */
  bottom: number;
  /** Room for the value axis's labels. */
  left: number;
}

/** "tile" fits a dashboard tile or a card in Vera's drawer; "wide" a chart on its own. */
export type ChartSize = "tile" | "wide";

export const CHART_BOXES: Record<ChartSize, ChartBox> = {
  tile: { width: 480, height: 240, top: 20, right: 12, bottom: 30, left: 52 },
  wide: { width: 720, height: 300, top: 20, right: 16, bottom: 30, left: 60 },
};

export interface PlotArea {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

/** The part of the box inside the axes. */
export function plotArea(box: ChartBox): PlotArea {
  return { left: box.left, right: box.width - box.right, top: box.top, bottom: box.height - box.bottom };
}

/** Bars are never thicker than this, so a chart with few categories keeps air between them. */
export const MAX_BAR_WIDTH = 28;
/** The rounding of a bar's data end. */
export const BAR_RADIUS = 4;
/** The gap between two touching segments of a stacked bar. */
export const SEGMENT_GAP = 2;

export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

/**
 * A bar's outline, rounded at its data end and square where it stands on the
 * baseline: the top for a positive bar, the bottom for a negative one
 * (`rounded` says which; "none" for a segment inside a stack).
 */
export function barPath(rect: Rect, rounded: "top" | "bottom" | "none" = "top", radius = BAR_RADIUS): string {
  const x = round2(rect.x);
  const y = round2(rect.y);
  const right = round2(rect.x + rect.width);
  const bottom = round2(rect.y + rect.height);
  const r = rounded === "none" ? 0 : round2(Math.max(0, Math.min(radius, rect.width / 2, rect.height)));
  if (r === 0) {
    return `M${x} ${y}H${right}V${bottom}H${x}Z`;
  }
  if (rounded === "top") {
    return `M${x} ${bottom}V${round2(y + r)}A${r} ${r} 0 0 1 ${round2(x + r)} ${y}H${round2(right - r)}A${r} ${r} 0 0 1 ${right} ${round2(y + r)}V${bottom}Z`;
  }
  return `M${x} ${y}H${right}V${round2(bottom - r)}A${r} ${r} 0 0 1 ${round2(right - r)} ${bottom}H${round2(x + r)}A${r} ${r} 0 0 1 ${x} ${round2(bottom - r)}Z`;
}

export interface XY {
  x: number;
  y: number;
}

/** A polyline through `points`, in order. */
export function linePath(points: readonly XY[]): string {
  return points.map((point, index) => `${index === 0 ? "M" : "L"}${round2(point.x)} ${round2(point.y)}`).join("");
}

/** The area between a line through `points` and the horizontal line at `baseline`. */
export function areaPath(points: readonly XY[], baseline: number): string {
  const first = points[0];
  const last = points[points.length - 1];
  if (first === undefined || last === undefined) {
    return "";
  }
  return `${linePath(points)}L${round2(last.x)} ${round2(baseline)}L${round2(first.x)} ${round2(baseline)}Z`;
}

/** "Engineeri…": text cut to `maxChars` characters with an ellipsis, or as it is when it fits. */
export function truncateLabel(text: string, maxChars: number): string {
  if (text.length <= maxChars) {
    return text;
  }
  if (maxChars <= 1) {
    return "…";
  }
  return `${text.slice(0, maxChars - 1).trimEnd()}…`;
}

/** About how wide one character of the charts' 11-unit text is. */
export const CHARACTER_WIDTH = 6.2;

/** How many characters of label fit in `width` units. */
export function charactersIn(width: number): number {
  return Math.max(1, Math.floor(width / CHARACTER_WIDTH));
}

/** Every how-many-th label to print so labels `step` apart never collide, each about `labelWidth` wide. */
export function labelInterval(step: number, labelWidth: number): number {
  return step <= 0 ? 1 : Math.max(1, Math.ceil(labelWidth / step));
}

/* The ring of a ring chart, drawn on a 100 × 100 box with a path length of 100. */

export const RING = { size: 100, radius: 38, stroke: 16 } as const;
/** The gap between two slices, as a share of the ring (out of 100). */
export const SLICE_GAP = 0.8;

export interface Arc {
  /** Where the slice starts, out of 100, clockwise from 12 o'clock. */
  start: number;
  /** How long it is, out of 100, after the gap. */
  length: number;
}

/** Each slice's arc, in order, with a small gap between slices when there are several. */
export function ringArcs(values: readonly number[]): Arc[] {
  const total = values.reduce((sum, value) => sum + Math.max(0, value), 0);
  if (total <= 0) {
    return values.map(() => ({ start: 0, length: 0 }));
  }
  const visible = values.filter((value) => value > 0).length;
  const gap = visible > 1 ? SLICE_GAP : 0;
  let start = 0;
  return values.map((value) => {
    const share = (Math.max(0, value) / total) * 100;
    const arc = { start: round2(start), length: round2(share > 0 ? Math.max(0, share - gap) : 0) };
    start += share;
    return arc;
  });
}
