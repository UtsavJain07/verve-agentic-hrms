import { BOARD_STAGES, stageLabel } from "./stages";
import type { BoardStage, StageCounts } from "./types";

/*
 * A job's funnel sparkline: one bar per stage, Applied to Hired, each as tall
 * as its count against the fullest stage. It is small, so it shows the shape;
 * the numbers are in its label (and in its tooltip).
 */

export interface FunnelBox {
  width: number;
  height: number;
  /** The space between two bars. */
  gap: number;
}

/** The sparkline's drawing area, in SVG units. */
export const FUNNEL_BOX: FunnelBox = { width: 76, height: 28, gap: 4 };

/** An empty stage keeps a thin stub, so the five places still read as five. */
export const EMPTY_BAR_HEIGHT = 1.5;
/** A stage with anyone in it is never drawn shorter than this, so one person never looks like nobody. */
export const MIN_BAR_HEIGHT = 4;

export interface FunnelBar {
  stage: BoardStage;
  count: number;
  x: number;
  y: number;
  width: number;
  height: number;
}

function round(value: number): number {
  return Math.round(value * 100) / 100;
}

/** The bars, left to right, standing on the bottom edge of `box`. */
export function funnelBars(counts: StageCounts, box: FunnelBox = FUNNEL_BOX): FunnelBar[] {
  const largest = Math.max(0, ...BOARD_STAGES.map((stage) => counts[stage]));
  const width = (box.width - box.gap * (BOARD_STAGES.length - 1)) / BOARD_STAGES.length;
  return BOARD_STAGES.map((stage, index) => {
    const count = Math.max(0, counts[stage]);
    const height = count === 0 ? EMPTY_BAR_HEIGHT : Math.max(MIN_BAR_HEIGHT, (count / largest) * box.height);
    return { stage, count, x: round(index * (width + box.gap)), y: round(box.height - height), width: round(width), height: round(height) };
  });
}

/** A bar's outline: rounded at the top, where its count ends, and square where it stands on the baseline. */
export function funnelBarPath(bar: Pick<FunnelBar, "x" | "y" | "width" | "height">, radius = 2): string {
  const r = round(Math.min(radius, bar.width / 2, bar.height));
  const right = round(bar.x + bar.width);
  const bottom = round(bar.y + bar.height);
  const shoulder = round(bar.y + r);
  return `M${bar.x} ${bottom}V${shoulder}A${r} ${r} 0 0 1 ${round(bar.x + r)} ${bar.y}H${round(right - r)}A${r} ${r} 0 0 1 ${right} ${shoulder}V${bottom}Z`;
}

/** One bar's tooltip: "Screening: 4". */
export function funnelBarLabel(bar: Pick<FunnelBar, "stage" | "count">): string {
  return `${stageLabel(bar.stage)}: ${bar.count}`;
}

/** Everyone the funnel counts: the open stages and the hired. */
export function funnelTotal(counts: StageCounts): number {
  return BOARD_STAGES.reduce((total, stage) => total + Math.max(0, counts[stage]), 0);
}

const PHRASES: Record<BoardStage, (count: string) => string> = {
  applied: (count) => `${count} applied`,
  screening: (count) => `${count} in screening`,
  interview: (count) => `${count} interviewing`,
  offer: (count) => `${count} with an offer`,
  hired: (count) => `${count} hired`,
};

/** "Candidates by stage: 12 applied, 6 in screening, 4 interviewing, 1 with an offer, none hired." */
export function funnelLabel(counts: StageCounts): string {
  if (funnelTotal(counts) === 0) {
    return "No candidates yet.";
  }
  const phrases = BOARD_STAGES.map((stage) => PHRASES[stage](counts[stage] > 0 ? String(counts[stage]) : "none"));
  return `Candidates by stage: ${phrases.join(", ")}.`;
}
