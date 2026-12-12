/*
 * Progress of goals and key results, worked out the way the API does it. A
 * key result's progress is how far its current value has come from its start
 * toward its target, clamped to 0–100 % and rounded once, half up, to 0.1. A
 * goal's is the mean of its key results' exact (unrounded) progress, rounded
 * once, half up, to 0.1 (0 without key results). The API sends both on every
 * read; the page works them out itself only to show a check-in at once,
 * before the API has answered.
 *
 * Values are decimals with two places (the API sends them as text, such as
 * "12.50"), so the sums run on whole hundredths with BigInt, and progress is
 * kept as an exact fraction until the one rounding: no floating-point error
 * can tip a value across a rounding boundary.
 */

type Decimal = string | number;

/** A decimal value as whole hundredths ("12.5" → 1250n), or null when it is not a number. */
function toHundredths(value: Decimal): bigint | null {
  const number = typeof value === "number" ? value : Number(value.trim() === "" ? Number.NaN : value);
  return Number.isFinite(number) ? BigInt(Math.round(number * 100)) : null;
}

/** An exact, non-negative fraction: numerator ÷ denominator. */
interface Fraction {
  numerator: bigint;
  denominator: bigint;
}

const NONE: Fraction = { numerator: 0n, denominator: 1n };
/** 100 %, in tenths of a percent. */
const FULL: Fraction = { numerator: 1000n, denominator: 1n };

/**
 * A key result's progress in tenths of a percent, exactly, clamped to
 * 0–1000. A target below the start ("cut open bugs from 40 to 10") counts
 * going down as progress.
 */
function progressInTenths(start: Decimal, target: Decimal, current: Decimal): Fraction {
  const from = toHundredths(start);
  const to = toHundredths(target);
  const now = toHundredths(current);
  if (from === null || to === null || now === null || from === to) {
    return NONE;
  }
  // 1000 × (now − from) ÷ (to − from), with a positive denominator.
  let numerator = (now - from) * 1000n;
  let denominator = to - from;
  if (denominator < 0n) {
    numerator = -numerator;
    denominator = -denominator;
  }
  if (numerator <= 0n) {
    return NONE;
  }
  if (numerator >= denominator * 1000n) {
    return FULL;
  }
  return { numerator, denominator };
}

/** A non-negative fraction of tenths rounded half up to a whole tenth: floor((2n + d) ÷ 2d), as a percent. */
function roundToTenth({ numerator, denominator }: Fraction): number {
  return Number((2n * numerator + denominator) / (2n * denominator)) / 10;
}

/** A key result's progress in percent, rounded once, half up, to 0.1. */
export function keyResultProgress(start: Decimal, target: Decimal, current: Decimal): number {
  return roundToTenth(progressInTenths(start, target, current));
}

/** What a key result's progress is worked out from. */
export interface Measures {
  start: Decimal;
  target: Decimal;
  current: Decimal;
}

/**
 * A goal's progress: the mean of its key results' unrounded progress,
 * rounded once, half up, to 0.1; 0 without key results.
 */
export function goalProgress(keyResults: readonly Measures[]): number {
  if (keyResults.length === 0) {
    return 0;
  }
  // The exact sum of the fractions, over the product of their denominators.
  const sum = keyResults.reduce<Fraction>((total, { start, target, current }) => {
    const part = progressInTenths(start, target, current);
    return {
      numerator: total.numerator * part.denominator + part.numerator * total.denominator,
      denominator: total.denominator * part.denominator,
    };
  }, NONE);
  return roundToTenth({ numerator: sum.numerator, denominator: sum.denominator * BigInt(keyResults.length) });
}

/** "58.3%", "100%": a progress value as people read it. */
export function formatPercent(value: number): string {
  return `${Number.isInteger(value) ? value : value.toFixed(1)}%`;
}

const MEASURE = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });

/** A key result's value with its unit: "12", "12 payslips", "45%". */
export function formatMeasure(value: Decimal, unit: string | null): string {
  const shown = MEASURE.format(Number(value));
  if (unit === null || unit.trim() === "") {
    return shown;
  }
  return unit.trim() === "%" ? `${shown}%` : `${shown} ${unit.trim()}`;
}

/** A value typed for a key result: up to twelve digits and two decimals, as the API stores it. */
export const DECIMAL_INPUT = /^-?\d{1,12}(?:\.\d{1,2})?$/;

/** The typed value as a number, or null when it is not a valid key-result value. */
export function parseMeasure(text: string): number | null {
  const trimmed = text.trim();
  return DECIMAL_INPUT.test(trimmed) ? Number(trimmed) : null;
}
