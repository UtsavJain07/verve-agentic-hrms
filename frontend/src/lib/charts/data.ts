import { columnLabel, dateGrain, dateValue, formatCell, formatDate, NO_VALUE, type DateGrain } from "./format";
import type { ChartData, ChartSpec, ResultCell, ResultColumn } from "./spec";

/*
 * Turns an answer's rows into what a chart draws: categories and series for
 * bars, points for lines, slices for a ring, one figure for a KPI. The API
 * checked the spec already; this checks again, because a chart that does not
 * fit its data must still show the data. Anything that does not fit becomes
 * a table, with the reason in words.
 */

/** A bar chart shows at most this many categories, as the API allows. */
export const MAX_CATEGORIES = 30;
/** A ring shows at most this many slices. */
export const MAX_SLICES = 8;
/** A chart splits into at most this many series. */
export const MAX_SERIES = 8;
/** The name of a catch-all category in the data, drawn in neutral grey. */
export const OTHER = "Other";

export interface Category {
  /** The raw value, as text: how rows are matched to the category. */
  key: string;
  /** The value as the axis and the table write it. */
  label: string;
}

/** One measure across the categories, in their order; null where a category has no value. */
export interface Series {
  name: string;
  values: (number | null)[];
}

export interface Point {
  /** Milliseconds since 1970 on a time axis, else the number itself. */
  x: number;
  y: number;
  /** The x value in words, for the point's tooltip. */
  label: string;
}

export interface LineSeries {
  name: string;
  points: Point[];
}

export interface Slice {
  label: string;
  value: number;
}

/** Columns over categories: side by side for "bar", stacked for "stacked_bar". */
interface ColumnPlot {
  categories: Category[];
  series: Series[];
  xLabel: string;
}

/** Lines over dates or numbers; "area" also fills under each line. */
interface LinePlot {
  axis: "date" | "number";
  grain: DateGrain;
  series: LineSeries[];
  xLabel: string;
}

export type Plot =
  | { kind: "kpi"; label: string; value: number | null }
  | ({ kind: "bar" } & ColumnPlot)
  | ({ kind: "stacked_bar" } & ColumnPlot)
  | ({ kind: "line" } & LinePlot)
  | ({ kind: "area" } & LinePlot)
  | { kind: "pie"; slices: Slice[] }
  | { kind: "empty" }
  | { kind: "table"; reason: string | null };

/** Why a chart became a table, in words. */
export const FALLBACK = {
  missingColumn: "The chart names a column this answer does not have, so it is shown as a table.",
  notNumeric: "The chart's measure is not a number, so the answer is shown as a table.",
  tooMany: "There are too many values to draw clearly, so the answer is shown as a table.",
  tooFew: "A line needs at least two points, so the answer is shown as a table.",
  negative: "A ring cannot show negative or empty values, so the answer is shown as a table.",
  badAxis: "The chart's axis does not fit this kind of value, so the answer is shown as a table.",
} as const;

type Lookup = Map<string, { index: number; column: ResultColumn }>;

function lookup(columns: readonly ResultColumn[]): Lookup {
  return new Map(columns.map((column, index) => [column.name, { index, column }]));
}

/** The number in a cell, or null when it holds none. */
function numberOf(cell: ResultCell | undefined): number | null {
  if (typeof cell === "number" && Number.isFinite(cell)) {
    return cell;
  }
  if (typeof cell === "string" && cell.trim() !== "" && Number.isFinite(Number(cell))) {
    return Number(cell);
  }
  return null;
}

/** A cell as the key that groups rows: the same value always gives the same key. */
function keyOf(cell: ResultCell | undefined): string {
  return cell === null || cell === undefined ? "" : String(cell);
}

/** The categories along x, in the order the rows first give them. */
function categoriesOf(rows: ChartData["rows"], index: number, column: ResultColumn): Category[] {
  const keys = [...new Set(rows.map((row) => keyOf(row[index])))];
  const grain = column.kind === "date" ? dateGrain(keys) : "day";
  const labelOf = (key: string) => {
    if (key === "") {
      return NO_VALUE;
    }
    return column.kind === "number" ? formatCell(numberOf(key), "number") : formatCell(key, column.kind, null, grain);
  };
  return keys.map((key) => ({ key, label: labelOf(key) }));
}

/** Adds `value` to the total kept under `key`; a value never seen stays null. */
function addTo(totals: Map<string, number | null>, key: string, value: number | null) {
  const before = totals.get(key) ?? null;
  totals.set(key, value === null ? before : (before ?? 0) + value);
}

/** One series per measure column (wide rows): "gross" and "employer" by month. */
function seriesPerMeasure(rows: ChartData["rows"], xIndex: number, categories: Category[], measures: { index: number; name: string }[]): Series[] {
  return measures.map((measure) => {
    const totals = new Map<string, number | null>();
    for (const row of rows) {
      addTo(totals, keyOf(row[xIndex]), numberOf(row[measure.index]));
    }
    return { name: columnLabel(measure.name), values: categories.map((category) => totals.get(category.key) ?? null) };
  });
}

/** One series per value of the series column (long rows): leave days by month, split by leave type. */
function seriesPerValue(rows: ChartData["rows"], xIndex: number, categories: Category[], seriesIndex: number, measureIndex: number): Series[] {
  const names = [...new Set(rows.map((row) => keyOf(row[seriesIndex])))];
  return names.map((name) => {
    const totals = new Map<string, number | null>();
    for (const row of rows) {
      if (keyOf(row[seriesIndex]) === name) {
        addTo(totals, keyOf(row[xIndex]), numberOf(row[measureIndex]));
      }
    }
    return { name: name === "" ? NO_VALUE : name, values: categories.map((category) => totals.get(category.key) ?? null) };
  });
}

/** Every measure the spec names, if each is a numeric column of the result. */
function measuresOf(spec: ChartSpec, columns: Lookup): { index: number; name: string }[] | string {
  const names = spec.y ?? [];
  if (names.length === 0) {
    return FALLBACK.missingColumn;
  }
  const measures: { index: number; name: string }[] = [];
  for (const name of names) {
    const found = columns.get(name);
    if (found === undefined) {
      return FALLBACK.missingColumn;
    }
    if (found.column.kind !== "number") {
      return FALLBACK.notNumeric;
    }
    measures.push({ index: found.index, name });
  }
  return measures;
}

function table(reason: string | null): Plot {
  return { kind: "table", reason };
}

function kpiOf(spec: ChartSpec, data: ChartData, measures: { index: number; name: string }[]): Plot {
  const measure = measures[0]!;
  return { kind: "kpi", label: columnLabel(measure.name), value: numberOf(data.rows[0]?.[measure.index]) };
}

function barsOf(spec: ChartSpec, data: ChartData, columns: Lookup, measures: { index: number; name: string }[], stacked: boolean): Plot {
  const x = spec.x ? columns.get(spec.x) : undefined;
  if (x === undefined) {
    return table(FALLBACK.missingColumn);
  }
  if (x.column.kind === "boolean") {
    return table(FALLBACK.badAxis);
  }
  const categories = categoriesOf(data.rows, x.index, x.column);
  if (categories.length > MAX_CATEGORIES) {
    return table(FALLBACK.tooMany);
  }
  const split = spec.series ? columns.get(spec.series) : undefined;
  if (spec.series && split === undefined) {
    return table(FALLBACK.missingColumn);
  }
  const series =
    split !== undefined ? seriesPerValue(data.rows, x.index, categories, split.index, measures[0]!.index) : seriesPerMeasure(data.rows, x.index, categories, measures);
  if (series.length > MAX_SERIES) {
    return table(FALLBACK.tooMany);
  }
  return { kind: stacked ? "stacked_bar" : "bar", categories, series, xLabel: columnLabel(x.column.name) };
}

function xValueOf(cell: ResultCell | undefined, axis: "date" | "number"): number | null {
  if (axis === "number") {
    return numberOf(cell);
  }
  if (typeof cell !== "string") {
    return null;
  }
  const time = dateValue(cell);
  return Number.isNaN(time) ? null : time;
}

function linesOf(spec: ChartSpec, data: ChartData, columns: Lookup, measures: { index: number; name: string }[], kind: "line" | "area"): Plot {
  const x = spec.x ? columns.get(spec.x) : undefined;
  if (x === undefined) {
    return table(FALLBACK.missingColumn);
  }
  if (x.column.kind !== "date" && x.column.kind !== "number") {
    return table(FALLBACK.badAxis);
  }
  const axis = x.column.kind;
  const grain = axis === "date" ? dateGrain(data.rows.map((row) => keyOf(row[x.index]))) : "day";
  const split = spec.series ? columns.get(spec.series) : undefined;
  if (spec.series && split === undefined) {
    return table(FALLBACK.missingColumn);
  }
  const pointOf = (row: readonly ResultCell[], measureIndex: number): Point | null => {
    const xValue = xValueOf(row[x.index], axis);
    const yValue = numberOf(row[measureIndex]);
    if (xValue === null || yValue === null) {
      return null;
    }
    const raw = keyOf(row[x.index]);
    return { x: xValue, y: yValue, label: axis === "date" ? formatDate(raw, grain) : formatCell(xValue, "number") };
  };
  const byX = (a: Point, b: Point) => a.x - b.x;
  let series: LineSeries[];
  if (split !== undefined) {
    const names = [...new Set(data.rows.map((row) => keyOf(row[split.index])))];
    series = names.map((name) => ({
      name: name === "" ? NO_VALUE : name,
      points: data.rows
        .filter((row) => keyOf(row[split.index]) === name)
        .map((row) => pointOf(row, measures[0]!.index))
        .filter((point): point is Point => point !== null)
        .sort(byX),
    }));
  } else {
    series = measures.map((measure) => ({
      name: columnLabel(measure.name),
      points: data.rows
        .map((row) => pointOf(row, measure.index))
        .filter((point): point is Point => point !== null)
        .sort(byX),
    }));
  }
  if (series.length > MAX_SERIES) {
    return table(FALLBACK.tooMany);
  }
  const distinctX = new Set(series.flatMap((line) => line.points.map((point) => point.x)));
  if (distinctX.size < 2) {
    return table(FALLBACK.tooFew);
  }
  return { kind, axis, grain, series, xLabel: columnLabel(x.column.name) };
}

function slicesOf(spec: ChartSpec, data: ChartData, columns: Lookup, measures: { index: number; name: string }[]): Plot {
  const x = spec.x ? columns.get(spec.x) : undefined;
  if (x === undefined) {
    return table(FALLBACK.missingColumn);
  }
  const categories = categoriesOf(data.rows, x.index, x.column);
  const [values] = seriesPerMeasure(data.rows, x.index, categories, measures.slice(0, 1));
  const slices = categories.map((category, index) => ({ label: category.label, value: values?.values[index] ?? 0 }));
  if (slices.length > MAX_SLICES) {
    return table(FALLBACK.tooMany);
  }
  if (slices.some((slice) => slice.value < 0) || slices.reduce((sum, slice) => sum + slice.value, 0) <= 0) {
    return table(FALLBACK.negative);
  }
  return { kind: "pie", slices };
}

/** What to draw for `data`: the spec's chart when the rows fit it, else a table with the reason. */
export function prepareChart(data: ChartData): Plot {
  const { spec, rows } = data;
  if (spec.type === "table") {
    return table(spec.fallback_reason ?? null);
  }
  if (rows.length === 0) {
    return { kind: "empty" };
  }
  const columns = lookup(data.columns);
  const measures = measuresOf(spec, columns);
  if (typeof measures === "string") {
    return table(measures);
  }
  switch (spec.type) {
    case "kpi":
      return kpiOf(spec, data, measures);
    case "bar":
      return barsOf(spec, data, columns, measures, false);
    case "stacked_bar":
      return barsOf(spec, data, columns, measures, true);
    case "line":
    case "area":
      return linesOf(spec, data, columns, measures, spec.type);
    case "pie":
      return slicesOf(spec, data, columns, measures);
  }
}

export interface StackPart {
  name: string;
  /** The series' place, which picks its colour. */
  position: number;
  /** Where the segment starts and ends, in data units. */
  from: number;
  to: number;
}

/**
 * The segments of one stacked column, bottom to top: each series' positive
 * value at category `index`, stacked from zero. Empty and negative values
 * take no segment.
 */
export function stackAt(series: readonly Series[], index: number): StackPart[] {
  return series.reduce<StackPart[]>((parts, current, position) => {
    const value = current.values[index] ?? null;
    if (value === null || value <= 0) {
      return parts;
    }
    const from = parts[parts.length - 1]?.to ?? 0;
    return [...parts, { name: current.name, position, from, to: from + value }];
  }, []);
}

/** Every value a plot draws, for its axis. */
export function plottedValues(plot: Plot): number[] {
  switch (plot.kind) {
    case "bar":
    case "stacked_bar":
      return plot.series.flatMap((series) => series.values.filter((value): value is number => value !== null));
    case "line":
    case "area":
      return plot.series.flatMap((series) => series.points.map((point) => point.y));
    case "pie":
      return plot.slices.map((slice) => slice.value);
    case "kpi":
      return plot.value === null ? [] : [plot.value];
    case "empty":
    case "table":
      return [];
  }
}
