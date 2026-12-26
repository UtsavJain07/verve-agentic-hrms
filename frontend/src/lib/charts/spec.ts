import type { components } from "@/lib/api/schema";
import { z } from "@/lib/zod";

type Schemas = components["schemas"];

/*
 * The chart an analytics answer is drawn with, as the API sends it. The API
 * has already checked the spec against the result's columns; these schemas
 * check the shape again wherever a chart arrives as untyped JSON (a copilot
 * run's `chart` event), and the drawing code still falls back to a table when
 * the data does not fit, so a chart never breaks a page.
 */

export const CHART_TYPES = ["kpi", "bar", "line", "area", "stacked_bar", "pie", "table"] as const satisfies readonly Schemas["ChartType"][];
export type ChartType = Schemas["ChartType"];

export const COLUMN_KINDS = ["number", "text", "date", "boolean"] as const satisfies readonly Schemas["ColumnKind"][];
export type ColumnKind = Schemas["ColumnKind"];

export type ChartSpec = Schemas["ChartSpec"];
export type ResultColumn = Schemas["ResultColumn"];
export type ResultCell = Schemas["ResultCell"];

export const chartSpecSchema = z.object({
  type: z.enum(CHART_TYPES),
  title: z.string(),
  x: z.string().nullish(),
  y: z.array(z.string()).default([]),
  series: z.string().nullish(),
  unit: z.string().nullish(),
  fallback_reason: z.string().nullish(),
}) satisfies z.ZodType<ChartSpec>;

export const resultColumnSchema = z.object({
  name: z.string(),
  kind: z.enum(COLUMN_KINDS),
}) satisfies z.ZodType<ResultColumn>;

export const resultCellSchema = z.union([z.string(), z.number(), z.boolean(), z.null()]) satisfies z.ZodType<ResultCell>;

/** What every chart is drawn from: the spec, and the rows it describes. */
export interface ChartData {
  spec: ChartSpec;
  columns: readonly ResultColumn[];
  rows: readonly (readonly ResultCell[])[];
}

/** How each type is named in words, for summaries and labels. */
export const CHART_TYPE_WORDS: Record<ChartType, string> = {
  kpi: "Figure",
  bar: "Bar chart",
  line: "Line chart",
  area: "Area chart",
  stacked_bar: "Stacked bar chart",
  pie: "Ring chart",
  table: "Table",
};
