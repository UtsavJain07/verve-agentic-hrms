import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { components } from "@/lib/api/schema";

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
