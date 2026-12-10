/*
 * Departments carry a hue from 0 to 7: one of the eight glazed colours
 * (--dept-1 … --dept-8 in globals.css). The class names are written out in
 * full so Tailwind finds them when it scans the source.
 */

const HUE_BACKGROUNDS = [
  "bg-dept-1",
  "bg-dept-2",
  "bg-dept-3",
  "bg-dept-4",
  "bg-dept-5",
  "bg-dept-6",
  "bg-dept-7",
  "bg-dept-8",
] as const;

const HUE_FILLS = [
  "fill-dept-1",
  "fill-dept-2",
  "fill-dept-3",
  "fill-dept-4",
  "fill-dept-5",
  "fill-dept-6",
  "fill-dept-7",
  "fill-dept-8",
] as const;

function normalised(hue: number): number {
  return ((Math.trunc(hue) % HUE_BACKGROUNDS.length) + HUE_BACKGROUNDS.length) % HUE_BACKGROUNDS.length;
}

/** The background class for a department's hue. */
export function hueBackground(hue: number): string {
  return HUE_BACKGROUNDS[normalised(hue)] ?? "bg-dept-8";
}

/** The SVG fill class for a department's hue (the org chart's minimap). */
export function hueFill(hue: number): string {
  return HUE_FILLS[normalised(hue)] ?? "fill-dept-8";
}

/** The CSS colour of a department's hue, for inline styles. */
export function hueColor(hue: number): string {
  return `var(--dept-${normalised(hue) + 1})`;
}
