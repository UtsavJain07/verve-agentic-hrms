import type { CSSProperties } from "react";
import type { Transition, Variants } from "motion/react";

/*
 * Verve's motion vocabulary. CSS uses the same values through the tokens in
 * globals.css (durations and springs sampled into `linear()` easings), so a
 * tile entering with CSS and a tile moving with Motion feel identical.
 */

/** Springs with mass 1, as stiffness/damping pairs. */
export const springs = {
  /** Quick UI feedback: toggles, pills, small state changes. */
  snappy: { type: "spring", stiffness: 420, damping: 32 },
  /** Things settling into the grid. */
  tile: { type: "spring", stiffness: 260, damping: 24 },
  /** Slow follow, such as tiles tilting toward the cursor. */
  soft: { type: "spring", stiffness: 140, damping: 20 },
} as const satisfies Record<string, Transition>;

/** Durations in seconds; the same as the CSS tokens duration-hover/ui/enter/hero. */
export const durations = {
  hover: 0.12,
  ui: 0.22,
  enter: 0.42,
  hero: 0.9,
} as const;

/** Page enter staggers in 30 ms steps, and only the first 12 items animate. */
export const STAGGER_STEP_SECONDS = 0.03;
export const MAX_STAGGERED_ITEMS = 12;

export function isStaggered(index: number): boolean {
  return index < MAX_STAGGERED_ITEMS;
}

/** Entrance delay in seconds for the item at `index` (0 for items past the cap). */
export function staggerDelay(index: number): number {
  return isStaggered(index) ? index * STAGGER_STEP_SECONDS : 0;
}

/**
 * Props for the CSS entrance utility `enter-tile`: items past the cap get no
 * animation at all, so long lists appear at once instead of trickling in.
 */
export function enterTileProps(index: number): { className?: string; style?: CSSProperties } {
  return isStaggered(index) ? { className: "enter-tile", style: { "--stagger": index } } : {};
}

/**
 * Status tiles drop in, then "lock into place" when their check is healthy;
 * a failing check's tile is left sitting a little loose. Pass the tile index
 * as `custom` to stagger. With reduced motion, tiles fade in and stay flush.
 */
export function lockInVariants(reducedMotion: boolean): Variants {
  if (reducedMotion) {
    const shown = { opacity: 1, transition: { duration: durations.ui } };
    return { hidden: { opacity: 0 }, locked: shown, loose: shown };
  }
  return {
    hidden: { opacity: 0, y: -14, rotate: -2.5, scale: 0.96 },
    locked: (index: number = 0) => ({
      opacity: 1,
      y: 0,
      rotate: 0,
      scale: 1,
      transition: { ...springs.tile, delay: staggerDelay(index) },
    }),
    loose: (index: number = 0) => ({
      opacity: 1,
      y: 3,
      rotate: -1.2,
      scale: 0.985,
      transition: { ...springs.soft, delay: staggerDelay(index) },
    }),
  };
}
