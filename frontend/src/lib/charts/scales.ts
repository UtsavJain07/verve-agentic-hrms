/*
 * Scales turn data into positions inside a chart's drawing box. A linear
 * scale maps numbers (and, for time, milliseconds) onto a range of SVG
 * units; a band scale gives each category an equal slot with air between.
 * Positions are rounded to hundredths, which keeps the SVG short.
 */

/** A position rounded to hundredths of an SVG unit. */
export function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

export interface LinearScale {
  domain: readonly [number, number];
  range: readonly [number, number];
  /** The position of `value`; values outside the domain land outside the range. */
  map: (value: number) => number;
}

/** Maps `domain` onto `range` in a straight line; a domain of one value maps to the range's middle. */
export function linearScale(domain: readonly [number, number], range: readonly [number, number]): LinearScale {
  const [d0, d1] = domain;
  const [r0, r1] = range;
  const span = d1 - d0;
  const map = span === 0 ? () => round2((r0 + r1) / 2) : (value: number) => round2(r0 + ((value - d0) / span) * (r1 - r0));
  return { domain, range, map };
}

/** A time axis: a linear scale over milliseconds since 1970. */
export function timeScale(domain: readonly [number, number], range: readonly [number, number]): LinearScale {
  return linearScale(domain, range);
}

export interface BandScale {
  keys: readonly string[];
  /** The distance from one slot's start to the next. */
  step: number;
  /** A slot's own width, without the air between slots. */
  bandwidth: number;
  /** Where `key`'s slot starts, or null for a key the scale does not hold. */
  start: (key: string) => number | null;
  /** The middle of `key`'s slot, or null for a key the scale does not hold. */
  center: (key: string) => number | null;
}

interface BandOptions {
  /** The share of each step left as air between slots, 0 to 1. */
  paddingInner?: number;
  /** The air before the first slot and after the last, in steps. */
  paddingOuter?: number;
}

/** Equal slots for `keys` across `range`, in the order given. */
export function bandScale(keys: readonly string[], range: readonly [number, number], { paddingInner = 0.25, paddingOuter = 0.15 }: BandOptions = {}): BandScale {
  const [r0, r1] = range;
  const count = keys.length;
  const step = count === 0 ? 0 : (r1 - r0) / Math.max(1, count - paddingInner + paddingOuter * 2);
  const bandwidth = step * (1 - paddingInner);
  const first = r0 + step * paddingOuter;
  const index = new Map(keys.map((key, position) => [key, position]));
  const start = (key: string) => {
    const position = index.get(key);
    return position === undefined ? null : round2(first + position * step);
  };
  const center = (key: string) => {
    const begin = start(key);
    return begin === null ? null : round2(begin + bandwidth / 2);
  };
  return { keys, step: round2(step), bandwidth: round2(bandwidth), start, center };
}
