import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { components } from "@/lib/api/schema";

import type { AbstainReason, Degradation, RetrievalMode } from "./ask-events";
import { QUESTION_MAX, QUESTION_MIN } from "./ask";

/*
 * The search playground: how one question was searched, stage by stage, for
 * the people who keep the policies. The API runs the same retrieval an
 * answer would, stops before any model writes, and shows every stage's list.
 */

type Schemas = components["schemas"];

/** A passage one stage of the search found, at its rank. */
export type StageHit = Schemas["StageHit"];
/** Whether the best passage scored high enough to answer from. */
export type AbstentionCheck = Schemas["AbstentionCheck"];
/** Where the abstention threshold comes from. */
export type ThresholdSource = Schemas["ThresholdSource"];
/** What each stage of the search found for a question. */
export type SearchExplain = Schemas["SearchExplain"];

export const SEARCH_MIN = QUESTION_MIN;
export const SEARCH_MAX = QUESTION_MAX;

/** How `q` was searched. Throws a ProblemError when the search is refused or cannot be made. */
export function fetchSearchExplain(q: string, signal?: AbortSignal): Promise<SearchExplain> {
  return unwrap(api.GET("/knowledge/search", { params: { query: { q } }, signal }));
}

/** The query for how `q` was searched; nothing runs until there is a question to search for. */
export function searchOptions(q: string) {
  return {
    queryKey: queryKeys.knowledge.search(q),
    queryFn: ({ signal }: { signal: AbortSignal }) => fetchSearchExplain(q, signal),
    enabled: q.length >= SEARCH_MIN,
    // A search is a costed request: the same question shows the same account until it is searched again.
    staleTime: Infinity,
  };
}

/* The four columns. */

export type StageId = "vector" | "keyword" | "fused" | "reranked";

export interface Stage {
  id: StageId;
  label: string;
  /** What the stage's score is. */
  detail: string;
}

export const STAGES: readonly Stage[] = [
  { id: "vector", label: "Vector", detail: "Nearest by meaning, cosine similarity" },
  { id: "keyword", label: "Keyword", detail: "Full-text match, headers weighted above the body" },
  { id: "fused", label: "Fused", detail: "Both lists by reciprocal rank fusion" },
  { id: "reranked", label: "Reranked", detail: "The fused top 20, scored by the reranker" },
];

/** The stage's list in rank order. */
export function stageHits(explain: SearchExplain, stage: StageId): StageHit[] {
  return [...explain[stage]].sort((a, b) => a.rank - b.rank);
}

/** Why a stage found nothing: it did not run, or nothing matched. */
export function emptyStageText(explain: SearchExplain, stage: StageId): string {
  const degraded = new Set(explain.degraded);
  if (stage === "vector" && (degraded.has("embeddings_unavailable") || explain.mode === "keyword_reranked" || explain.mode === "keyword_only")) {
    return "Skipped: the embeddings are unavailable.";
  }
  if (stage === "reranked" && (degraded.has("reranker_unavailable") || explain.mode === "hybrid_fused" || explain.mode === "keyword_only")) {
    return "Skipped: the reranker is unavailable or switched off.";
  }
  return "No passage found.";
}

/** "A" … "Z", then "AA" …: one tag per passage, so the same passage can be followed across the columns. */
export function tagOf(index: number): string {
  let tag = "";
  let rest = index;
  do {
    tag = String.fromCharCode(65 + (rest % 26)) + tag;
    rest = Math.floor(rest / 26) - 1;
  } while (rest >= 0);
  return tag;
}

/** Each passage's tag, in the order a reader meets them: the final ones first, then column by column. */
export function passageTags(explain: SearchExplain): Map<string, string> {
  const tags = new Map<string, string>();
  for (const hit of [explain.selected, ...STAGES.map((stage) => stageHits(explain, stage.id))].flat()) {
    if (!tags.has(hit.chunk_id)) {
      tags.set(hit.chunk_id, tagOf(tags.size));
    }
  }
  return tags;
}

/**
 * A score's share of its column's range, from 0 to 1, for its bar. Scores
 * differ in scale from stage to stage (cosine, text rank, fused rank, the
 * reranker's), so each column is scaled on its own, from zero or its lowest
 * score when that is below zero.
 */
export function barShare(score: number, scores: readonly number[]): number {
  if (scores.length === 0) {
    return 0;
  }
  const low = Math.min(0, ...scores);
  const high = Math.max(...scores);
  if (high <= low) {
    return 1;
  }
  return Math.min(1, Math.max(0, (score - low) / (high - low)));
}

/** A score to three significant figures, such as 0.0164 or 0.812. */
export function formatScore(score: number | null): string {
  if (score === null || !Number.isFinite(score)) {
    return "–";
  }
  return String(Number(score.toPrecision(3)));
}

/* The final five. */

export interface FinalRow {
  hit: StageHit;
  /** Its number among the passages an answer would cite; null for one passed over. */
  place: number | null;
  /** Passed over: two passages of its section were chosen already. */
  capped: boolean;
}

/** The list the final passages are picked from: the reranked one, or the best that ran. */
function pickedFrom(explain: SearchExplain): StageHit[] {
  for (const stage of ["reranked", "fused", "keyword", "vector"] as const) {
    if (explain[stage].length > 0) {
      return stageHits(explain, stage);
    }
  }
  return [];
}

/**
 * The passages an answer would cite, in order, with the ones passed over for
 * the section cap (at most two per section) where they fell among them.
 */
export function finalRows(explain: SearchExplain): FinalRow[] {
  const places = new Map(explain.selected.map((hit, index) => [hit.chunk_id, index + 1]));
  const candidates = pickedFrom(explain);
  const lastPicked = candidates.reduce((last, hit, index) => (places.has(hit.chunk_id) ? index : last), -1);
  const rows: FinalRow[] = candidates
    .slice(0, lastPicked + 1)
    .filter((hit) => places.has(hit.chunk_id) || hit.capped)
    .map((hit) => {
      const place = places.get(hit.chunk_id) ?? null;
      return { hit, place, capped: place === null };
    });
  // A picked passage missing from the list it was picked from still shows, after the others.
  const shown = new Set(rows.map((row) => row.hit.chunk_id));
  for (const hit of explain.selected) {
    if (!shown.has(hit.chunk_id)) {
      rows.push({ hit, place: places.get(hit.chunk_id) ?? null, capped: false });
    }
  }
  return rows;
}

/** "Leave policy v2 · Sick leave › Carry forward": where a passage is. */
export function hitPlace(hit: Pick<StageHit, "title" | "version_number" | "section_path">): string {
  const section = hit.section_path.join(" › ");
  return section === "" ? `${hit.title} v${hit.version_number}` : `${hit.title} v${hit.version_number} · ${section}`;
}

/* The abstention check, the mode and what was worked around, in words. */

export const MODE_LABELS: Record<RetrievalMode, string> = {
  hybrid_reranked: "Hybrid, reranked",
  hybrid_fused: "Hybrid, fused without the reranker",
  keyword_reranked: "Keywords, reranked",
  keyword_only: "Keywords only",
  none: "No search",
};

export const DEGRADATION_LABELS: Record<Degradation, string> = {
  embeddings_unavailable: "Embeddings unavailable: keyword search only",
  reranker_unavailable: "Reranker unavailable: the fused order is kept",
  llm_unavailable: "Model unavailable",
  quota_exhausted: "Free model quota used up",
  budget_exceeded: "Run budget exceeded",
  grounding_lexical: "Sentences checked by shared words",
};

const ABSTAIN_REASON_LABELS: Record<AbstainReason, string> = {
  low_score: "the best score is under τ",
  no_results: "no passage was found",
  not_covered: "the sources do not cover it",
};

/** "Would abstain: the best score is under τ", or "Would answer". */
export function verdictOf(check: AbstentionCheck): string {
  if (!check.abstain) {
    return "Would answer";
  }
  return check.reason === null ? "Would abstain" : `Would abstain: ${ABSTAIN_REASON_LABELS[check.reason]}`;
}

/** Where τ comes from, in words: provisional until it is tuned on recordings of the dev questions. */
export function thresholdSourceOf(source: ThresholdSource | null): string {
  switch (source) {
    case null:
      return "no threshold set";
    case "provisional":
      return "provisional, not tuned yet";
    case "fake":
      return "tuned on the demo models' recordings";
    case "calibrated":
      return "calibrated on the real models' recordings";
  }
}

export interface TimingRow {
  label: string;
  ms: number;
}

/** Each stage's time in the order the API lists them, such as "Vector 42 ms". */
export function timingRows(timings: Readonly<Record<string, number>>): TimingRow[] {
  return Object.entries(timings).map(([stage, ms]) => {
    const words = stage.replaceAll("_", " ");
    return { label: words.charAt(0).toUpperCase() + words.slice(1), ms };
  });
}
