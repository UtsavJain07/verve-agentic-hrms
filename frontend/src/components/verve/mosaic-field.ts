/*
 * The maths behind the landing page's drifting mosaic, kept free of the DOM so
 * it can be unit tested. The field is an endless grid in "world" coordinates:
 * every cell decides from a hash of its position whether it holds a tile and
 * what colour that tile is, so a tile keeps its look while the grid drifts.
 */

/** Tile edge and the grout around it, in CSS pixels. */
export const TILE_SIZE = 30;
export const GROUT = 8;
export const PITCH = TILE_SIZE + GROUT;
export const TILE_RADIUS = 4;

/** Drift speed of the whole field, in CSS pixels per second (right and up). */
export const DRIFT = { x: 7, y: -4 } as const;

/** How far the cursor's pull reaches, in CSS pixels. */
export const POINTER_RADIUS = 190;

/** Share of cells that hold a tile at all, and of those, share that carry a department colour. */
const LIT_SHARE = 0.56;
const TINTED_SHARE = 0.14;

/** Departments colour the field in patches this many cells wide and tall. */
const REGION_COLS = 7;
const REGION_ROWS = 5;

/** Number of department hues (the --dept-1…--dept-8 tokens). */
export const HUE_COUNT = 8;

/**
 * A fast integer hash of a grid position, mapped to [0, 1). The same inputs
 * always give the same number, which is what keeps the field stable.
 */
export function hash2(x: number, y: number, seed = 0): number {
  let h = (Math.imul(x, 0x27d4eb2d) ^ Math.imul(y, 0x165667b1) ^ Math.imul(seed + 1, 0x5bd1e995)) | 0;
  h = Math.imul(h ^ (h >>> 15), 0x2c1b3c6d);
  h = Math.imul(h ^ (h >>> 12), 0x297a2d39);
  h ^= h >>> 15;
  return (h >>> 0) / 4_294_967_296;
}

export interface MosaicCell {
  /** False for an empty cell: grout only. */
  lit: boolean;
  /** Department hue 0-7, or null for a neutral tile drawn in the ink colour. */
  hue: number | null;
  /** Resting opacity of the tile. */
  alpha: number;
  /** Shimmer phase in [0, 1), so neighbouring tiles never pulse together. */
  phase: number;
}

const EMPTY_CELL: MosaicCell = { lit: false, hue: null, alpha: 0, phase: 0 };

/** What the cell at grid position (col, row) holds. */
export function cellAt(col: number, row: number): MosaicCell {
  if (hash2(col, row) >= LIT_SHARE) {
    return EMPTY_CELL;
  }
  const phase = hash2(col, row, 3);
  if (hash2(col, row, 1) < TINTED_SHARE) {
    // Tinted tiles take their region's hue, so colours gather in patches like departments.
    const regionHue = Math.floor(hash2(Math.floor(col / REGION_COLS), Math.floor(row / REGION_ROWS), 2) * HUE_COUNT);
    return { lit: true, hue: regionHue, alpha: 0.11 + hash2(col, row, 4) * 0.11, phase };
  }
  return { lit: true, hue: null, alpha: 0.025 + hash2(col, row, 4) * 0.035, phase };
}

/** A slow breathing of each tile's opacity, between 70% and 100% of its resting value. */
export function shimmer(cell: MosaicCell, seconds: number): number {
  return cell.alpha * (0.85 + 0.15 * Math.sin(seconds * 0.9 + cell.phase * Math.PI * 2));
}

/**
 * How strongly the cursor pulls on a point `distance` pixels away: 1 under
 * the cursor, easing smoothly to 0 at POINTER_RADIUS.
 */
export function pointerInfluence(distance: number): number {
  if (distance >= POINTER_RADIUS) {
    return 0;
  }
  const t = 1 - distance / POINTER_RADIUS;
  return t * t * (3 - 2 * t);
}

/**
 * How far the field has drifted after `seconds` of animation. Cell (col, row)
 * is drawn at (col × PITCH + x, row × PITCH + y) on screen.
 */
export function travelAt(seconds: number): { x: number; y: number } {
  return { x: seconds * DRIFT.x, y: seconds * DRIFT.y };
}

/**
 * The grid cells that cover a viewport of `width` × `height` pixels after the
 * field has drifted by (`travelX`, `travelY`), with one spare cell on each side.
 */
export function visibleRange(
  width: number,
  height: number,
  travelX: number,
  travelY: number,
): { firstCol: number; lastCol: number; firstRow: number; lastRow: number } {
  const firstCol = Math.floor(-travelX / PITCH) - 1;
  const firstRow = Math.floor(-travelY / PITCH) - 1;
  return {
    firstCol,
    lastCol: firstCol + Math.ceil(width / PITCH) + 2,
    firstRow,
    lastRow: firstRow + Math.ceil(height / PITCH) + 2,
  };
}
