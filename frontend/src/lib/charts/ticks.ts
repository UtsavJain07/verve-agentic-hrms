import type { DateGrain } from "./format";

/*
 * Where an axis puts its ticks. Number axes step by 1, 2 or 5 times a power
 * of ten and widen to whole steps, so the gridlines fall on round values.
 * Time axes tick on whole days or on the first of a month, with an interval
 * that keeps the labels apart.
 */

/** Removes the float noise of multiplying a step: 0.30000000000000004 → 0.3. */
function clean(value: number): number {
  return Number(value.toPrecision(12));
}

/** The step between about `count` ticks over `span`: 1, 2 or 5 times a power of ten. */
export function niceStep(span: number, count: number): number {
  if (!(span > 0) || !Number.isFinite(span)) {
    return 1;
  }
  const rough = span / Math.max(1, count);
  const power = 10 ** Math.floor(Math.log10(rough));
  const fraction = rough / power;
  const nice = fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 5 ? 5 : 10;
  return clean(nice * power);
}

export interface NiceTicks {
  /** The data's range widened to whole steps. */
  domain: [number, number];
  ticks: number[];
  step: number;
}

interface TickOptions {
  /** About how many ticks to aim for. */
  count?: number;
  /** Counts of people never get a tick at 2.5: the step is a whole number. */
  integer?: boolean;
}

/** Ticks covering `min` to `max`; a flat range is widened so it still has an axis. */
export function niceTicks(min: number, max: number, { count = 5, integer = false }: TickOptions = {}): NiceTicks {
  let low = Number.isFinite(min) ? min : 0;
  let high = Number.isFinite(max) ? max : 1;
  if (low > high) {
    [low, high] = [high, low];
  }
  if (low === high) {
    // One value: an axis from zero to it, or one unit either side of zero.
    if (low > 0) {
      low = 0;
    } else if (low < 0) {
      high = 0;
    } else {
      high = 1;
    }
  }
  let step = niceStep(high - low, count);
  if (integer) {
    step = Math.max(1, Math.round(step));
  }
  const first = Math.floor(clean(low / step));
  const last = Math.ceil(clean(high / step));
  const ticks: number[] = [];
  for (let index = first; index <= last; index += 1) {
    ticks.push(clean(index * step));
  }
  return { domain: [clean(first * step), clean(last * step)], ticks, step };
}

interface ValueTickOptions {
  /** Bars and areas measure from zero, so their axis always includes it. */
  zero: boolean;
  count?: number;
  /** Money and shares can fall between whole numbers; counts of people and days cannot. */
  unit?: string | null;
}

const FRACTIONAL_UNITS: ReadonlySet<string> = new Set(["inr", "percent", "ratio"]);

/** The value axis for `values`: from zero when `zero`, whole steps when every value is whole. */
export function valueTicks(values: readonly number[], { zero, count = 4, unit = null }: ValueTickOptions): NiceTicks {
  if (values.length === 0) {
    return niceTicks(0, 1, { count, integer: true });
  }
  const min = Math.min(...values, ...(zero ? [0] : []));
  const max = Math.max(...values, ...(zero ? [0] : []));
  const whole = values.every((value) => Number.isInteger(value)) && (unit === null || !FRACTIONAL_UNITS.has(unit));
  return niceTicks(min, max, { count, integer: whole });
}

const DAY_MS = 86_400_000;
const DAY_INTERVALS = [1, 2, 7, 14] as const;
/** The widest of the day intervals: past it, a daily axis ticks by month. */
const WIDEST_DAY_INTERVAL = 14;
const MONTH_INTERVALS = [1, 2, 3, 6, 12] as const;

/** The first of each month from `start`'s month to `end`, as milliseconds. */
function monthStarts(start: number, end: number): number[] {
  const date = new Date(start);
  let year = date.getUTCFullYear();
  let month = date.getUTCMonth();
  if (date.getUTCDate() !== 1) {
    month += 1;
  }
  const starts: number[] = [];
  for (let time = Date.UTC(year, month, 1); time <= end; time = Date.UTC(year, month, 1)) {
    starts.push(time);
    month += 1;
    if (month === 12) {
      month = 0;
      year += 1;
    }
  }
  return starts;
}

/** Every `interval`-th item, counting from the first. */
function everyNth<T>(items: readonly T[], interval: number): T[] {
  return items.filter((_, index) => index % interval === 0);
}

/** The smallest interval from `intervals` that leaves at most `maxTicks` of `count` items. */
function intervalFor(count: number, intervals: readonly number[], maxTicks: number): number {
  return intervals.find((interval) => Math.ceil(count / interval) <= maxTicks) ?? intervals[intervals.length - 1] ?? 1;
}

/**
 * Ticks for a time axis from `start` to `end` (milliseconds, UTC midnights):
 * days when the range is short and the data is daily, else firsts of months.
 * At most `maxTicks` of them.
 */
export function timeTicks(start: number, end: number, grain: DateGrain, maxTicks = 6): number[] {
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) {
    return [];
  }
  const days = Math.round((end - start) / DAY_MS) + 1;
  if (grain === "day" && days <= maxTicks * WIDEST_DAY_INTERVAL) {
    const interval = intervalFor(days, DAY_INTERVALS, maxTicks);
    const all = Array.from({ length: days }, (_, index) => start + index * DAY_MS);
    return everyNth(all, interval);
  }
  const months = monthStarts(start, end);
  return everyNth(months, intervalFor(months.length, MONTH_INTERVALS, maxTicks));
}
