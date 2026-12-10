/*
 * The colours of a person's avatar tile. The API gives every person a tile
 * colour (#rrggbb, a shade of their department's hue); the initials on it
 * must stay readable on every one of those shades, in both themes.
 */

const BLACK = "#000000";
const WHITE = "#ffffff";

/** WCAG relative luminance of a #rrggbb colour, from 0 (black) to 1 (white). */
export function relativeLuminance(hex: string): number {
  const channels = [1, 3, 5].map((start) => Number.parseInt(hex.slice(start, start + 2), 16) / 255);
  const [red = 0, green = 0, blue = 0] = channels.map((value) =>
    value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4,
  );
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

/** The WCAG contrast ratio of two #rrggbb colours, from 1 to 21. */
export function contrastRatio(first: string, second: string): number {
  const [lighter, darker] = [relativeLuminance(first), relativeLuminance(second)].sort((a, b) => b - a);
  return ((lighter ?? 0) + 0.05) / ((darker ?? 0) + 0.05);
}

/**
 * Black or white, whichever contrasts more with `background`. Every shade the
 * API hands out reaches at least 4.5:1 with one of the two (the WCAG AA level
 * for normal text), which the unit tests check for the whole palette.
 */
export function inkOn(background: string): string {
  return contrastRatio(background, BLACK) >= contrastRatio(background, WHITE) ? BLACK : WHITE;
}

const HEX_COLOR = /^#[0-9a-f]{6}$/i;

/** The tile colour to paint, falling back to a neutral slate if the value is not a #rrggbb colour. */
export function safeTileColor(value: string | null | undefined): string {
  return value && HEX_COLOR.test(value) ? value : "#8c9bb0";
}
