import type { EvalRunSummary, ProvenanceView } from "@/lib/api/types";

/*
 * The evaluation suites and runs in words. The overview's cards carry their
 * own labels from the API; a run's page names its suite from here, with the
 * same words.
 */

export type SuiteName = EvalRunSummary["suite"];

export const SUITE_LABELS: Record<SuiteName, string> = {
  rag: "Policy answers",
  agent: "Assistant tasks",
  redteam: "Red team",
  text2sql: "Ask your data",
  screening: "Resume screening",
  judge: "Judge agreement",
};

export const SPLIT_LABELS: Record<EvalRunSummary["split"], string> = {
  dev: "Development split",
  test: "Test split",
};

/** What a split's status in the dataset registry means. */
export const REGISTRY_LABELS: Record<ProvenanceView["registry_status"], string> = {
  draft: "draft",
  reviewed: "reviewed",
  frozen: "frozen",
};

export const SOURCE_LABELS: Record<ProvenanceView["sources"][number], string> = {
  live: "the models themselves",
  fake: "the stand-in models",
};

/** "the models themselves and the stand-in models": who answered the run's calls. */
export function sourcesText(sources: ProvenanceView["sources"]): string {
  if (sources.length === 0) {
    return "no model call";
  }
  return sources.map((source) => SOURCE_LABELS[source]).join(" and ");
}

/** "120 items", or "40 items × 3 trials". */
export function itemsText(items: number, trials: number): string {
  const count = new Intl.NumberFormat("en-IN").format(items);
  const base = `${count} ${items === 1 ? "item" : "items"}`;
  return trials > 1 ? `${base} × ${trials} trials` : base;
}
