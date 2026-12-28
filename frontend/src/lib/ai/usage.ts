import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { components } from "@/lib/api/schema";
import { formatDate } from "@/lib/charts/format";

import type { LlmMode } from "./meta";

/*
 * Today's model calls against their free limits, for the AI usage card.
 * A model's requests, tokens, classes and latencies count only the calls it
 * answered itself, which count against its quota; calls answered from its
 * recordings are counted apart (`replayed`), and the stand-in models have
 * entries of their own, without limits.
 */

type Schemas = components["schemas"];

export type AiUsage = Schemas["AiUsage"];
export type ModelUsage = Schemas["ModelUsage"];
export type NeuronUsage = Schemas["NeuronUsage"];
export type MinuteWindow = Schemas["MinuteWindow"];
export type BreakerState = Schemas["BreakerState"];
export type RecordSource = Schemas["RecordSource"];

/** The budget classes the API counts calls by, in the card's order. */
export const BUDGET_CLASSES = ["interactive", "background", "eval"] as const;
export type BudgetClass = (typeof BUDGET_CLASSES)[number];

/** How often the card asks again. */
export const USAGE_REFRESH_MS = 30_000;

/** Today's usage. Throws a ProblemError when it is refused or cannot be read. */
export function fetchAiUsage(signal?: AbortSignal): Promise<AiUsage> {
  return unwrap(api.GET("/admin/ai-usage", { signal }));
}

/** The card's query, asked again every 30 seconds while the card is on screen. */
export function usageOptions() {
  return {
    queryKey: queryKeys.ai.usage,
    queryFn: ({ signal }: { signal: AbortSignal }) => fetchAiUsage(signal),
    refetchInterval: USAGE_REFRESH_MS,
    staleTime: USAGE_REFRESH_MS - 5_000,
  };
}

/* What the card shows, worked out without the DOM. */

/** The registry's reserve when the API leaves it out: 40% of every daily limit is kept for interactive calls. */
export const DEFAULT_RESERVE = 0.4;

/** A chat model has daily limits to measure against; embedding, reranking and stand-in models do not. */
export function isChatModel(usage: ModelUsage): boolean {
  return usage.limits.rpd !== undefined || usage.limits.tpd !== undefined;
}

/** While recording, who answers a call not recorded yet; null in the modes that do not record. */
export function recordSourceNote(mode: LlmMode, source: RecordSource): string | null {
  if (mode !== "record" && mode !== "replay_or_record") {
    return null;
  }
  return source === "live" ? "Calls not recorded yet go to the providers." : "Calls not recorded yet go to the stand-in models.";
}

export type GaugeTone = "jade" | "marigold" | "vermilion";

/** Green below the reserve line, marigold in the reserve, vermilion when nearly out. */
export function gaugeTone(used: number, limit: number | null | undefined, reserve: number): GaugeTone {
  if (limit == null || limit <= 0) {
    return "jade";
  }
  const share = used / limit;
  if (share >= 0.9) {
    return "vermilion";
  }
  return share >= 1 - reserve ? "marigold" : "jade";
}

/** "31%", "<1%" for a sliver, or a dash with nothing to measure against. */
export function percentOf(used: number, limit: number | null | undefined): string {
  if (limit == null || limit <= 0) {
    return "–";
  }
  const share = (used / limit) * 100;
  return `${share > 0 && share < 1 ? "<1" : Math.min(100, Math.round(share))}%`;
}

export interface Tick {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

/**
 * The reserve mark across a ring gauge (radius 42, stroke 9, in a 100 × 100
 * box), at `share` of the way round clockwise from 12 o'clock: where
 * background and eval calls stop.
 */
export function reserveTick(share: number, radius = 42, stroke = 9): Tick {
  const angle = Math.min(1, Math.max(0, share)) * 2 * Math.PI;
  const inner = radius - stroke / 2 - 2;
  const outer = radius + stroke / 2 + 2;
  const round = (value: number) => Math.round(value * 100) / 100;
  return {
    x1: round(50 + inner * Math.sin(angle)),
    y1: round(50 - inner * Math.cos(angle)),
    x2: round(50 + outer * Math.sin(angle)),
    y2: round(50 - outer * Math.cos(angle)),
  };
}

export const CLASS_LABELS: Record<BudgetClass, string> = {
  interactive: "Interactive",
  background: "Background",
  eval: "Evaluation",
};

export interface ClassShare {
  /** The class as the API names it. */
  budgetClass: string;
  label: string;
  count: number;
  /** Its share of all the classes together, from 0 to 1. */
  share: number;
}

function isBudgetClass(name: string): name is BudgetClass {
  return (BUDGET_CLASSES as readonly string[]).includes(name);
}

/** The classes' counts and shares: the three known ones in a fixed order, then any other the API sends. */
export function classShares(byClass: Readonly<Record<string, number>>): ClassShare[] {
  const names = [...BUDGET_CLASSES, ...Object.keys(byClass).filter((name) => !isBudgetClass(name)).sort()];
  const total = names.reduce((sum, name) => sum + (byClass[name] ?? 0), 0);
  return names.map((name) => {
    const count = byClass[name] ?? 0;
    return { budgetClass: name, label: isBudgetClass(name) ? CLASS_LABELS[name] : name, count, share: total > 0 ? count / total : 0 };
  });
}

export const MODE_LABELS: Record<LlmMode, string> = {
  live: "Live",
  record: "Recording",
  replay: "Replay",
  replay_or_record: "Replay, recording misses",
  fake: "Demo models",
};

export const MODE_DETAILS: Record<LlmMode, string> = {
  live: "Every call goes to the providers and counts against the free limits.",
  record: "Every call goes to the providers and is recorded for replay.",
  replay: "Calls are played back from recordings and count against nothing.",
  replay_or_record: "Recorded calls are played back; the rest go to the providers and are recorded.",
  fake: "Stand-in models answer on this machine and count against nothing.",
};

export const BREAKER_LABELS: Record<BreakerState, string> = {
  closed: "Closed",
  open: "Open",
  half_open: "Half open",
};

const NUMBER = new Intl.NumberFormat("en-IN");

/** 12345 -> "12,345". */
export function formatCount(value: number): string {
  return NUMBER.format(value);
}

/** Neurons keep up to one decimal: 12.5 -> "12.5", 1234 -> "1,234". */
export function formatNeurons(value: number): string {
  return new Intl.NumberFormat("en-IN", { maximumFractionDigits: 1 }).format(value);
}

/** "$0.0123": what today's calls would have cost on the providers' price lists. */
export function formatUsd(value: number): string {
  if (value <= 0) {
    return "$0.00";
  }
  return `$${value < 1 ? value.toPrecision(2) : value.toFixed(2)}`;
}

/*
 * The last days of model calls, for the history under today's cards: each
 * model's requests, tokens, rate limits, failovers and errors per UTC day,
 * with its daily limits. Replayed calls are counted apart there too.
 */

export type AiUsageHistory = Schemas["AiUsageHistory"];
export type ModelHistory = Schemas["ModelHistory"];
export type UsagePoint = Schemas["UsagePoint"];

/** How many days the history shows. */
export const HISTORY_DAYS = 14;

/** The history of the last `days` days. Throws a ProblemError when it is refused or cannot be read. */
export function fetchAiUsageHistory(days: number, signal?: AbortSignal): Promise<AiUsageHistory> {
  return unwrap(api.GET("/admin/ai-usage/history", { params: { query: { days } }, signal }));
}

/** The history's query: past days change little, so it is read once and kept for five minutes. */
export function historyOptions(days: number = HISTORY_DAYS) {
  return {
    queryKey: queryKeys.ai.usageHistory(days),
    queryFn: ({ signal }: { signal: AbortSignal }) => fetchAiUsageHistory(days, signal),
    staleTime: 5 * 60_000,
  };
}

const DAY_MS = 86_400_000;

function dayValue(day: string): number {
  return Date.parse(`${day.slice(0, 10)}T00:00:00Z`);
}

/**
 * The `days` days the history covers, oldest first, so a quiet day still has
 * its place. They end on the latest day any model has calls: the API counts
 * days by its own clock, which replay freezes, so the browser's date is no
 * guide. Empty without a call at all.
 */
export function historyDays(models: readonly ModelHistory[], days: number = HISTORY_DAYS): string[] {
  const times = models.flatMap((model) => model.points.map((point) => dayValue(point.day))).filter((time) => !Number.isNaN(time));
  if (times.length === 0) {
    return [];
  }
  const last = Math.max(...times);
  const first = Math.min(Math.min(...times), last - (Math.max(1, days) - 1) * DAY_MS);
  return Array.from({ length: Math.round((last - first) / DAY_MS) + 1 }, (_, index) => new Date(first + index * DAY_MS).toISOString().slice(0, 10));
}

/** A day with no call at all. */
export function emptyPoint(day: string): UsagePoint {
  return { day, requests: 0, input_tokens: 0, output_tokens: 0, rate_limited: 0, failovers: 0, errors: 0, replayed: 0 };
}

/** The model's points on each of `days`, a quiet day as zeros. */
export function pointsOn(model: ModelHistory, days: readonly string[]): UsagePoint[] {
  const byDay = new Map(model.points.map((point) => [point.day.slice(0, 10), point]));
  return days.map((day) => byDay.get(day) ?? emptyPoint(day));
}

/** The calls that met trouble on a day: rate limited (429) or moved to another model. */
export function troubleCount(point: UsagePoint): number {
  return point.rate_limited + point.failovers;
}

/** Whether the model made or replayed any call in the days shown. */
export function hasCalls(model: ModelHistory): boolean {
  return model.points.some((point) => point.requests + point.replayed + point.rate_limited + point.failovers + point.errors > 0);
}

/** Models with a daily request limit first (the chat models), then the rest, each group by name. */
export function orderModels(models: readonly ModelHistory[]): ModelHistory[] {
  return [...models].sort((a, b) => Number(b.rpd !== null) - Number(a.rpd !== null) || a.model.localeCompare(b.model));
}

export interface HistoryTotals {
  requests: number;
  replayed: number;
  trouble: number;
  tokens: number;
}

/** A model's totals over the days shown. */
export function historyTotals(points: readonly UsagePoint[]): HistoryTotals {
  return points.reduce<HistoryTotals>(
    (sum, point) => ({
      requests: sum.requests + point.requests,
      replayed: sum.replayed + point.replayed,
      trouble: sum.trouble + troubleCount(point),
      tokens: sum.tokens + point.input_tokens + point.output_tokens,
    }),
    { requests: 0, replayed: 0, trouble: 0, tokens: 0 },
  );
}

/** The daily limit is drawn inside the chart while the busiest day reaches at least a quarter of it; far above, it is named under the chart instead. */
export const LIMIT_IN_VIEW = 4;

/** Whether the daily request limit `rpd` is drawn as a line, given the busiest day's counted requests. */
export function limitInView(rpd: number | null, busiest: number): rpd is number {
  return rpd !== null && rpd > 0 && busiest > 0 && rpd <= busiest * LIMIT_IN_VIEW;
}

/** "Daily limit 1,000 requests: the busiest day used 31%." and its variants, for under a model's chart. */
export function limitNote(rpd: number | null, busiest: number): string {
  if (rpd === null || rpd <= 0) {
    return "No daily request limit.";
  }
  const limit = `Daily limit ${formatCount(rpd)} requests`;
  if (busiest <= 0) {
    return `${limit}: no call counted against it in these days.`;
  }
  return `${limit}: the busiest day used ${percentOf(busiest, rpd)}.`;
}

function plural(count: number, one: string, many: string): string {
  return `${formatCount(count)} ${count === 1 ? one : many}`;
}

/** "26 Oct 2026: 40 requests counted, 3 replayed, 1 rate limited or moved, no errors", a day's tooltip. */
export function dayTitle(point: UsagePoint): string {
  const errors = point.errors === 0 ? "no errors" : plural(point.errors, "error", "errors");
  return `${formatDate(point.day)}: ${plural(point.requests, "request", "requests")} counted, ${formatCount(point.replayed)} replayed, ${formatCount(troubleCount(point))} rate limited or moved, ${errors}`;
}

/** What a model's chart shows, in a sentence, for screen readers. */
export function historySummary(model: ModelHistory, points: readonly UsagePoint[]): string {
  const totals = historyTotals(points);
  const busiest = points.reduce<UsagePoint | null>((top, point) => (top === null || point.requests > top.requests ? point : top), null);
  const parts = [
    `${model.model}, ${points.length} days: ${plural(totals.requests, "request", "requests")} counted against its limits`,
    `${formatCount(totals.replayed)} replayed`,
    `${formatCount(totals.trouble)} rate limited or moved to another model`,
  ];
  const peak = busiest !== null && busiest.requests > 0 ? ` The busiest day was ${formatDate(busiest.day)}, with ${plural(busiest.requests, "request", "requests")}.` : "";
  return `${parts.join(", ")}.${peak} ${limitNote(model.rpd, busiest?.requests ?? 0)}`;
}
