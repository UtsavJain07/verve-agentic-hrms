import type { ColumnKind, ResultCell } from "./spec";

/*
 * Numbers, money and dates as the charts write them. Numbers use Indian digit
 * grouping (1,23,456), money is in rupees (₹), and large values on an axis
 * are shortened the Indian way: thousands (K), lakhs (L) and crores (Cr).
 * Dates are calendar dates, so they are written in UTC and never shift with
 * the reader's time zone.
 */

/** The units the analytics catalogue gives numeric columns. */
export type MeasureUnit = "count" | "percent" | "ratio" | "inr" | "days" | "minutes";

const MEASURE_UNITS: ReadonlySet<string> = new Set<MeasureUnit>(["count", "percent", "ratio", "inr", "days", "minutes"]);

/** A unit from the API, or null when it is none of the known ones. */
export function measureUnit(unit: string | null | undefined): MeasureUnit | null {
  return unit != null && MEASURE_UNITS.has(unit) ? (unit as MeasureUnit) : null;
}

const GROUPED = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });
const GROUPED_ONE = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 1 });
const WHOLE = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

/** "1,23,456.5": Indian digit grouping, at most two decimals. */
export function formatNumber(value: number): string {
  return GROUPED.format(value);
}

/** The Indian steps for shortening a number, largest first. */
const COMPACT_STEPS = [
  { size: 1e7, suffix: "Cr" },
  { size: 1e5, suffix: "L" },
  { size: 1e3, suffix: "K" },
] as const;

/** "12.5L", "1.2Cr", "45K", "950": a number shortened for an axis, one decimal at most. */
export function formatCompact(value: number): string {
  const size = Math.abs(value);
  const step = COMPACT_STEPS.find((candidate) => size >= candidate.size);
  if (step === undefined) {
    return GROUPED_ONE.format(value);
  }
  return `${GROUPED_ONE.format(value / step.size)}${step.suffix}`;
}

/** Rupees: whole rupees from ₹100 up, paise below. */
function formatRupees(value: number, compact: boolean): string {
  const sign = value < 0 ? "-" : "";
  const size = Math.abs(value);
  if (compact) {
    return `${sign}₹${formatCompact(size)}`;
  }
  return `${sign}₹${size >= 100 ? WHOLE.format(size) : GROUPED.format(size)}`;
}

interface MeasureOptions {
  /** Shorten large values (12.5L), as an axis does. */
  compact?: boolean;
  /** Leave out word units (days, minutes), as an axis does: its title says them once. */
  bare?: boolean;
}

/**
 * A measured value in its unit: "₹1,23,456", "12.5%", "3 days", "1,204".
 * A ratio (0.125) is written as a percentage (12.5%).
 */
export function formatMeasure(value: number, unit: string | null | undefined, { compact = false, bare = false }: MeasureOptions = {}): string {
  const plain = compact ? formatCompact(value) : formatNumber(value);
  switch (measureUnit(unit)) {
    case "inr":
      return formatRupees(value, compact);
    case "percent":
      return `${GROUPED_ONE.format(value)}%`;
    case "ratio":
      return `${GROUPED_ONE.format(value * 100)}%`;
    case "days":
      return bare ? plain : `${plain} ${value === 1 ? "day" : "days"}`;
    case "minutes":
      return bare ? plain : `${plain} min`;
    case "count":
    case null:
      return plain;
  }
}

/** Whether a set of dates are all firsts of a month, so they read as months. */
export type DateGrain = "day" | "month";

const DAY = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const MONTH = new Intl.DateTimeFormat("en-GB", { month: "short", year: "numeric", timeZone: "UTC" });
const DAY_MONTH = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
const MONTH_ONLY = new Intl.DateTimeFormat("en-GB", { month: "short", timeZone: "UTC" });

/** Milliseconds since 1970 for an ISO date or date-time; NaN when it is not one. */
export function dateValue(iso: string): number {
  return Date.parse(/^\d{4}-\d{2}-\d{2}$/.test(iso) ? `${iso}T00:00:00Z` : iso);
}

/** "month" when every date is the first of its month (as the monthly views give them), else "day". */
export function dateGrain(values: readonly string[]): DateGrain {
  const dated = values.filter((value) => !Number.isNaN(dateValue(value)));
  return dated.length > 0 && dated.every((value) => new Date(dateValue(value)).getUTCDate() === 1) ? "month" : "day";
}

/** "Apr 2026" for a month, "1 Apr 2026" for a day; the text as it is when it is not a date. */
export function formatDate(iso: string, grain: DateGrain = "day"): string {
  const time = dateValue(iso);
  if (Number.isNaN(time)) {
    return iso;
  }
  return (grain === "month" ? MONTH : DAY).format(time);
}

/**
 * A date on an axis: "Apr", with the year where it starts ("Jan 2027") or on
 * the first tick; days as "5 Apr".
 */
export function formatDateTick(time: number, grain: DateGrain, first: boolean): string {
  if (grain === "day") {
    return DAY_MONTH.format(time);
  }
  const date = new Date(time);
  return first || date.getUTCMonth() === 0 ? MONTH.format(time) : MONTH_ONLY.format(time);
}

/** "headcount_start" → "Headcount start": a column's name in words. */
export function columnLabel(name: string): string {
  const words = name.replace(/_/g, " ").replace(/\s+/g, " ").trim();
  return words.length === 0 ? name : `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}

/** What a missing value reads as in a table. */
export const NO_VALUE = "–";

/** One cell of a result, as a table shows it. */
export function formatCell(cell: ResultCell, kind: ColumnKind, unit?: string | null, grain: DateGrain = "day"): string {
  if (cell === null) {
    return NO_VALUE;
  }
  if (typeof cell === "boolean") {
    return cell ? "Yes" : "No";
  }
  if (typeof cell === "number") {
    return formatMeasure(cell, kind === "number" ? unit : null, { bare: true });
  }
  return kind === "date" ? formatDate(cell, grain) : cell;
}

/**
 * A word unit as a column heading adds it: "Leave (days)". Money and
 * percentages carry their sign in every cell instead, and counts need none.
 */
export function unitSuffix(unit: string | null | undefined): string {
  switch (measureUnit(unit)) {
    case "days":
      return " (days)";
    case "minutes":
      return " (minutes)";
    case "inr":
    case "percent":
    case "ratio":
    case "count":
    case null:
      return "";
  }
}

/** "1 row", "2,500 rows". */
export function rowCountText(count: number): string {
  return `${formatNumber(count)} ${count === 1 ? "row" : "rows"}`;
}
