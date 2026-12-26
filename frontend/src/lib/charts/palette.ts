import { OTHER } from "./data";

/*
 * Series colours, from the theme's own tokens so both themes get their own
 * steps. The order was checked with a colour-vision simulation: each colour
 * stays distinct from its neighbours for red-green colour blindness and for
 * normal vision, in the dark theme and the light one. Series take the colours
 * in this fixed order, never cycled: a chart with more than eight is shown as
 * its table instead. A series or slice the data itself names "Other" is
 * neutral grey. Lapis is left out on purpose: it marks what
 * the AI does. Colour is never the only cue: every chart has a legend or
 * labels, and a table.
 */
export const SERIES_COLORS = [
  "var(--terracotta)",
  "var(--dept-4)",
  "var(--loc-2)",
  "var(--marigold)",
  "var(--dept-5)",
  "var(--loc-1)",
  "var(--dept-8)",
  "var(--dept-6)",
] as const;

/** The colour of a series or slice named "Other". */
export const OTHER_COLOR = "var(--text-muted)";

/** The colour of the series at `index`, or the neutral one for "Other". */
export function seriesColor(index: number, name?: string): string {
  if (name === OTHER) {
    return OTHER_COLOR;
  }
  return SERIES_COLORS[index] ?? OTHER_COLOR;
}
