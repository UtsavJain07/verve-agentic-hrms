/*
 * Rupees as people read them. The API sends every amount as a decimal string
 * such as "81234.50" (never a float, so nothing is lost on the way); payroll
 * pages turn them into text here and nowhere else, so every figure on a run,
 * a payslip or a chart is grouped and rounded the same way.
 */

/** An amount as the API sends it: a decimal string of rupees, to the paisa. */
export type Money = string;

export interface RupeeOptions {
  /** Keep the paise ("₹1,234.50"), as payslip lines do; otherwise whole rupees. */
  paise?: boolean;
  /** Lakh and crore with three significant digits ("₹41.2 L", "₹4.12 Cr"), for chart labels. */
  compact?: boolean;
}

const LAKH = 100_000;
const CRORE = 10_000_000;
/** Between a compact number and its unit, so "4.12 Cr" never breaks across lines. */
const NO_BREAK = "\u00a0";
/** A true minus sign, the width of a plus, as Verve writes changes elsewhere. */
const MINUS = "−";

const WHOLE = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
const WITH_PAISE = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const SIGNIFICANT = new Intl.NumberFormat("en-IN", { maximumSignificantDigits: 3 });

/** The amount as a number, for arithmetic that only draws (charts, bars); NaN when it is not a number. */
export function toAmount(value: Money | number): number {
  return typeof value === "number" ? value : Number(value);
}

function compactDigits(amount: number): string {
  if (amount >= CRORE) {
    return `${SIGNIFICANT.format(amount / CRORE)}${NO_BREAK}Cr`;
  }
  if (amount >= LAKH) {
    return `${SIGNIFICANT.format(amount / LAKH)}${NO_BREAK}L`;
  }
  return WHOLE.format(amount);
}

/**
 * "81234.5" → "₹81,235"; with paise "₹81,234.50"; compact "₹81,235", and for
 * larger amounts "₹41.2 L" or "₹4.12 Cr". Indian digit grouping throughout.
 * Text that is not a number comes back as it was, never as a made-up zero.
 */
export function formatRupees(value: Money | number, options: RupeeOptions = {}): string {
  const amount = toAmount(value);
  if (!Number.isFinite(amount)) {
    return String(value);
  }
  const size = Math.abs(amount);
  const digits = options.compact ? compactDigits(size) : (options.paise ? WITH_PAISE : WHOLE).format(size);
  // Rounding can leave "-0"; a sign only shows on an amount that is still below zero once written.
  const negative = amount < 0 && /[1-9]/.test(digits);
  return `${negative ? MINUS : ""}₹${digits}`;
}

/**
 * The exact sum of amounts, as a decimal string: added in whole paise, so
 * "0.10" + "0.20" is "0.30" and not a float's "0.30000000000000004".
 */
export function addMoney(...amounts: readonly (Money | number)[]): Money {
  const paise = amounts.reduce<number>((sum, amount) => sum + Math.round(toAmount(amount) * 100), 0);
  // Text that is not a number makes the sum "NaN", which formatRupees shows as it is.
  return (paise / 100).toFixed(2);
}

/** The share of `part` in `whole` as a whole percentage ("78%"); "0%" against nothing. */
export function shareOf(part: Money | number, whole: Money | number): string {
  const top = toAmount(part);
  const bottom = toAmount(whole);
  if (!Number.isFinite(top) || !Number.isFinite(bottom) || bottom <= 0) {
    return "0%";
  }
  return `${Math.round((top / bottom) * 100)}%`;
}
