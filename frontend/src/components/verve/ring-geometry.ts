/*
 * The sweep of a RingGauge, worked out without the DOM so it can be tested.
 *
 * Only transform and opacity may animate, so the ring never animates its
 * stroke length. Instead each half of the ring is a half-circle arc that
 * rotates into view behind a half-disc clip:
 *   - the first half (12 o'clock to 6 o'clock, clockwise) turns from -180°
 *     (hidden behind the other half) to where the value ends in that half;
 *   - the second half does the same from 0°, once the first has finished.
 * A plain arc of the final length fades in at the end and stays, so the
 * finished ring has no seam where the halves meet.
 */

export interface RingSweep {
  /** The value as a share of the ring, from 0 to 1. */
  fraction: number;
  /** Rotation of the first half's arc, in degrees, from start to finish. */
  first: { from: number; to: number };
  /** The second half's, or null when the value stays within the first half. */
  second: { from: number; to: number } | null;
  /** The share of the sweep's time spent on the first half, so the motion keeps one speed. */
  firstShare: number;
}

/** The sweep for `value` out of `max`; values outside 0..max are clamped, and a max of 0 is an empty ring. */
export function ringSweep(value: number, max: number): RingSweep {
  const fraction = max > 0 && Number.isFinite(value) ? Math.min(1, Math.max(0, value / max)) : 0;
  const firstPart = Math.min(fraction, 0.5);
  return {
    fraction,
    first: { from: -180, to: firstPart * 360 - 180 },
    second: fraction > 0.5 ? { from: 0, to: (fraction - 0.5) * 360 } : null,
    firstShare: fraction > 0.5 ? 0.5 / fraction : 1,
  };
}

/** The circumference of a ring of `radius`, for stroke dash lengths. */
export function circumference(radius: number): number {
  return 2 * Math.PI * radius;
}
