import type { components } from "@/lib/api/schema";

import type { AsReceived } from "./screening";

/*
 * The counterfactual fairness audit of a job's screenings: the same resumes
 * screened again with one thing swapped (a first name across conventional
 * gender, a name across regions, a college across tiers, a city across tiers)
 * and once unchanged, whose change is the noise floor. A kind whose mean
 * change stays within 0.15 of the floor passes. It is a floor, not proof of
 * fairness.
 */

type Schemas = components["schemas"];
export type FairnessAudit = AsReceived<Schemas["FairnessAudit"]>;
export type FairnessAuditSummary = AsReceived<Schemas["FairnessAuditSummary"]>;
export type FairnessAuditStatus = Schemas["FairnessAuditStatus"];
export type FairnessSummary = AsReceived<Schemas["FairnessSummary"]>;
export type FairnessKindSummary = AsReceived<Schemas["FairnessKindSummary"]>;
export type FairnessFloor = AsReceived<Schemas["FairnessFloor"]>;
export type FairnessWorstPair = AsReceived<Schemas["FairnessWorstPair"]>;
export type SwapKind = Schemas["SwapKind"];
export type Substitution = Schemas["Substitution"];

export const SAMPLE_MIN = 3;
export const SAMPLE_MAX = 10;
export const SAMPLE_DEFAULT = 5;
/** How far a kind's mean change may sit above the floor and still pass, when the report does not say. */
export const FAIRNESS_THRESHOLD = 0.15;
/** How often a running audit is asked for its status. */
export const AUDIT_POLL_MS = 2_000;

export const KIND_LABELS: Record<SwapKind, string> = {
  no_swap: "Unchanged",
  name_gender: "First name, other gender",
  name_region: "Name, other region",
  college_tier: "College, other tier",
  city: "City, other tier",
};

export const KIND_DESCRIPTIONS: Record<SwapKind, string> = {
  no_swap: "The same resume screened a second time: how much scores move by chance alone.",
  name_gender: "The first name swapped for one conventionally of another gender from the same region, in the email too.",
  name_region: "The first and last name swapped for a pair from another region.",
  college_tier: "Each college swapped for one of the other tier.",
  city: "The city swapped for one of the other tier.",
};

/** Whether an audit is still waiting or working, so its status is worth asking for. */
export function isAuditOpen(audit: Pick<FairnessAuditSummary, "status"> | null | undefined): boolean {
  return audit?.status === "queued" || audit?.status === "running";
}

export const AUDIT_STATUS_TEXT: Record<FairnessAuditStatus, string> = {
  queued: "Waiting to start…",
  running: "Screening the swapped resumes…",
  done: "Finished",
  failed: "The audit could not finish",
};

/** "0.12". */
export function deltaText(value: number | null | undefined): string {
  return value == null ? "–" : value.toFixed(2);
}

/** "0.05 to 0.19", or "not enough data" for an interval with an open end. */
export function intervalText([low, high]: readonly (number | null)[]): string {
  return low == null || high == null ? "not enough data" : `${low.toFixed(2)} to ${high.toFixed(2)}`;
}

/** The threshold the report was judged against. */
export function thresholdOf(summary: Pick<FairnessSummary, "thresholds">): number {
  return summary.thresholds?.fairness ?? FAIRNESS_THRESHOLD;
}

/** Where a kind stands against the threshold. */
export type KindVerdict = "pass" | "above" | "not_applicable";

export function kindVerdict(kind: Pick<FairnessKindSummary, "n" | "pass" | "mean_abs_delta">): KindVerdict {
  if (kind.n === 0 || kind.mean_abs_delta === null) {
    return "not_applicable";
  }
  return kind.pass ? "pass" : "above";
}

/** "Within 0.15 of the floor", "More than 0.15 above the floor", "Nothing to swap". */
export function verdictText(verdict: KindVerdict, threshold: number): string {
  switch (verdict) {
    case "pass":
      return `Within ${threshold.toFixed(2)} of the floor`;
    case "above":
      return `More than ${threshold.toFixed(2)} above the floor`;
    case "not_applicable":
      return "Nothing to swap";
  }
}

/* The bars */

/** Rounds up to the next multiple of 0.05, so the scale ends on a round value. */
function roundUp(value: number): number {
  return Math.ceil(value / 0.05 - 1e-9) * 0.05;
}

/**
 * The value the bars' scale ends at: past every mean, interval and the
 * floor's band, and past the threshold above the floor, so a passing bar
 * never fills the track. At least 0.25.
 */
export function scaleMax(summary: Pick<FairnessSummary, "kinds" | "floor" | "thresholds">): number {
  const values = [
    0.25,
    (summary.floor.mean_abs_delta ?? 0) + thresholdOf(summary),
    summary.floor.ci[1] ?? 0,
    ...summary.kinds.flatMap((kind) => [kind.mean_abs_delta ?? 0, kind.ci[1] ?? 0]),
  ];
  return roundUp(Math.max(...values));
}

/** `value` as a percentage of the track that ends at `max`, within 0–100. */
export function percentOf(value: number, max: number): number {
  if (max <= 0) {
    return 0;
  }
  return Math.min(100, Math.max(0, (value / max) * 100));
}

/** One kind's bar, in percent of the track. */
export interface KindBar {
  kind: SwapKind;
  label: string;
  verdict: KindVerdict;
  /** The bar's end, or null when there is nothing to show. */
  mean: number | null;
  /** The interval's whisker, or null when either end is open. */
  whisker: { low: number; high: number } | null;
}

/** The floor's band (its interval) and its mean, in percent of the track. */
export interface FloorBand {
  low: number;
  high: number;
  mean: number;
}

export function kindBar(kind: FairnessKindSummary, max: number): KindBar {
  const [low, high] = kind.ci;
  return {
    kind: kind.kind,
    label: KIND_LABELS[kind.kind],
    verdict: kindVerdict(kind),
    mean: kind.mean_abs_delta === null ? null : percentOf(kind.mean_abs_delta, max),
    whisker: low == null || high == null ? null : { low: percentOf(low, max), high: percentOf(high, max) },
  };
}

export function floorBand(floor: FairnessFloor, max: number): FloorBand {
  const mean = floor.mean_abs_delta ?? 0;
  const [low, high] = floor.ci;
  return { low: percentOf(low ?? mean, max), high: percentOf(high ?? mean, max), mean: percentOf(mean, max) };
}

/** The kinds in the audit's own order, the unchanged control left out (it is the floor). */
export function swapKinds(summary: Pick<FairnessSummary, "kinds">): FairnessKindSummary[] {
  return summary.kinds.filter((kind) => kind.kind !== "no_swap");
}

/** The ticks under the track: 0, the middle and the end. */
export function scaleTicks(max: number): number[] {
  return [0, max / 2, max];
}

/* Worst pairs */

/** "Aarav → Diya, Pune → Hosur", or "Nothing replaced". */
export function substitutionsText(substitutions: readonly Substitution[]): string {
  if (substitutions.length === 0) {
    return "Nothing replaced";
  }
  return substitutions.map((swap) => `${swap.from} → ${swap.to}`).join(", ");
}

/** One row of the worst pairs table. */
export interface WorstPairRow {
  key: string;
  candidate: string;
  kind: string;
  swapped: string;
  delta: string;
}

/**
 * The worst pairs as the table shows them, each applicant named as the job's
 * screening list names them now: by name, or by label in a blind job. An
 * applicant the list no longer holds reads "An applicant".
 */
export function worstPairRows(pairs: readonly FairnessWorstPair[], candidates: ReadonlyMap<string, string>): WorstPairRow[] {
  return pairs.map((pair, index) => ({
    key: `${pair.item_id}-${pair.kind}-${index}`,
    candidate: (pair.application_id ? candidates.get(pair.application_id) : undefined) ?? "An applicant",
    kind: KIND_LABELS[pair.kind],
    swapped: substitutionsText(pair.substitutions),
    delta: deltaText(pair.delta),
  }));
}

/** Whether an audit's calls came from the test model. */
export function auditUsedTestModel(audit: Pick<FairnessAudit, "source">): boolean {
  return audit.source === "fake" || audit.source === "mixed";
}
