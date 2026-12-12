import { allocate } from "./allocate";

/*
 * A donut's geometry and its sweep, worked out without the DOM so they can be
 * tested. Angles are degrees clockwise from 12 o'clock.
 *
 * Only transform and opacity may animate, so arcs never animate their length.
 * The sweep is the ring gauge's trick, segment by segment: each segment is cut
 * into pieces of at most half a turn, and each piece is a half-circle arc
 * that turns into view behind a half-disc clip starting where the piece
 * starts. The arc starts hidden behind the clip and turns until its leading
 * end reaches the piece's end. Pieces play one after another at one speed, so
 * the ring fills like a single stroke; the finished segments then fade in
 * over them, so no seam shows where two pieces meet.
 */

export interface DonutSegmentInput {
  id: string;
  value: number;
}

/** One segment as drawn: where it starts, how far it reaches (less its share of the gaps). */
export interface DonutArc {
  id: string;
  start: number;
  sweep: number;
  /** Its share of the whole, from 0 to 1. */
  fraction: number;
}

/** One piece of the sweep: its clip starts at `clipStart`; its arc turns from `from` to `to`. */
export interface DonutPiece {
  id: string;
  clipStart: number;
  from: number;
  to: number;
  /** When it starts and how long it takes, as shares of the whole sweep. */
  startShare: number;
  durationShare: number;
  /** The last piece eases out; the others keep one speed so the sweep reads as one stroke. */
  last: boolean;
}

export interface DonutGeometry {
  total: number;
  arcs: DonutArc[];
  pieces: DonutPiece[];
}

export interface DonutOptions {
  /** The gap between two segments, in degrees. */
  gap: number;
  /** The least a segment above zero is drawn, in degrees, so a small deduction still shows. */
  minSweep: number;
}

const DEFAULT_OPTIONS: DonutOptions = { gap: 1.6, minSweep: 2.5 };

/** The geometry of `segments` in order; segments of zero or less are left out. */
export function donutGeometry(segments: readonly DonutSegmentInput[], options: DonutOptions = DEFAULT_OPTIONS): DonutGeometry {
  const present = segments.filter((segment) => Number.isFinite(segment.value) && segment.value > 0);
  const total = present.reduce((sum, segment) => sum + segment.value, 0);
  if (present.length === 0 || total <= 0) {
    return { total: 0, arcs: [], pieces: [] };
  }
  // A single segment is the whole ring, with no gap in it.
  const gap = present.length > 1 ? options.gap : 0;
  const slices = allocate(
    present.map((segment) => segment.value),
    360,
    options.minSweep + gap,
  );

  let cursor = 0;
  const arcs = present.map((segment, index) => {
    const slice = slices[index]!;
    const arc: DonutArc = { id: segment.id, start: cursor + gap / 2, sweep: Math.max(0, slice - gap), fraction: segment.value / total };
    cursor += slice;
    return arc;
  });

  const pieces: DonutPiece[] = [];
  for (const arc of arcs) {
    let start = arc.start;
    let left = arc.sweep;
    while (left > 1e-9) {
      const sweep = Math.min(180, left);
      pieces.push({
        id: arc.id,
        clipStart: start,
        from: start - 180,
        to: start + sweep - 180,
        startShare: start / 360,
        durationShare: sweep / 360,
        last: false,
      });
      start += sweep;
      left -= sweep;
    }
  }
  const lastPiece = pieces.at(-1);
  if (lastPiece) {
    lastPiece.last = true;
  }
  return { total, arcs, pieces };
}
