import type { ChartData } from "@/lib/charts/spec";
import type { GuardCheck, GuardrailChannel, GuardrailDayCount, GuardrailEvent, GuardrailSource } from "@/lib/api/types";

import { humanize } from "./format";

/*
 * What the guardrails did, as counts only: events per day and check for the
 * stacked chart, and the words for a check, an action, a source and a
 * channel in the event list. No event's text is ever read or shown.
 */

/** What a check did about what it found. */
export type GuardAction = GuardrailEvent["action"];

/** Each check's short name, for a legend or a table cell. */
export const CHECK_NAMES: Record<GuardCheck, string> = {
  input: "Input screen",
  numbers: "Numbers",
  citations: "Citations",
  scope: "Scope",
  support: "Support",
  leakage: "Instruction leakage",
  secrets: "Secrets",
  tool_scope: "Token scopes",
  safety: "Disclosure policy",
};

export const ACTION_NAMES: Record<GuardAction, string> = {
  flag: "Flagged",
  regenerate: "Regenerated",
  fallback: "Fell back",
  block: "Blocked",
};

export const SOURCE_NAMES: Record<GuardrailSource, string> = {
  heuristics: "Heuristics",
  model: "Model",
  rules: "Rules",
};

export const CHANNEL_NAMES: Record<GuardrailChannel, string> = {
  chat: "Vera",
  policy_answer: "Policy answers",
  mcp: "AI connections",
  analytics: "Ask your data",
};

/** The actions in the order the summary lists them, mildest first. */
export const ACTION_ORDER: readonly GuardAction[] = ["flag", "regenerate", "fallback", "block"];

/** The stacked chart draws at most this many checks; the rest are added up as "Other". */
export const MAX_CHECKS = 8;
const OTHER = "Other";

/** The checks by their total count, largest first, ties by name: the chart's series order. */
function checksByCount(days: readonly GuardrailDayCount[]): GuardCheck[] {
  const totals = new Map<GuardCheck, number>();
  for (const entry of days) {
    totals.set(entry.check, (totals.get(entry.check) ?? 0) + entry.count);
  }
  return [...totals.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([check]) => check);
}

/**
 * The days as rows for a stacked bar chart, one series per check. With more
 * checks than the chart has colours, the smallest are added up as "Other",
 * which the chart draws in neutral grey.
 */
export function guardrailChartData(days: readonly GuardrailDayCount[], dayCount: number): ChartData {
  const order = checksByCount(days);
  const shown = new Set(order.length > MAX_CHECKS ? order.slice(0, MAX_CHECKS - 1) : order);
  const totals = new Map<string, number>();
  for (const entry of days) {
    const name = shown.has(entry.check) ? CHECK_NAMES[entry.check] : OTHER;
    const key = `${entry.day}\u0000${name}`;
    totals.set(key, (totals.get(key) ?? 0) + entry.count);
  }
  const seriesOrder = [...order.filter((check) => shown.has(check)).map((check) => CHECK_NAMES[check]), OTHER];
  const dayList = [...new Set(days.map((entry) => entry.day))].sort();
  const rows = dayList.flatMap((day) =>
    seriesOrder.flatMap((name) => {
      const count = totals.get(`${day}\u0000${name}`);
      return count === undefined ? [] : [[day, name, count] as const];
    }),
  );
  return {
    spec: {
      type: "stacked_bar",
      title: `Guardrail events by check, last ${dayCount} days`,
      x: "day",
      y: ["events"],
      series: "check",
      unit: "count",
      fallback_reason: null,
    },
    columns: [
      { name: "day", kind: "date" },
      { name: "check", kind: "text" },
      { name: "events", kind: "number" },
    ],
    rows,
  };
}

/** All the events in the summary's days. */
export function totalEvents(days: readonly GuardrailDayCount[]): number {
  return days.reduce((sum, entry) => sum + entry.count, 0);
}

/** A resume guard check's outcome in words: "quote_unverified" → "Quote unverified". */
export function outcomeName(outcome: string): string {
  return humanize(outcome);
}
