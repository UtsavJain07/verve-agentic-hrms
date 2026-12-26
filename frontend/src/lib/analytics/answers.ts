import type { components } from "@/lib/api/schema";
import type { Permission } from "@/lib/api/types";
import type { ChartSpec } from "@/lib/charts/spec";

/*
 * Ask your data, in the browser's terms: what an answer is, how it is shown
 * and where its pins live. The API does the work (writing the SQL, checking
 * it against the analytics views, running it as the asker); these helpers
 * only decide what the page says about the outcome.
 */

type Schemas = components["schemas"];

export type AnalyticsAnswer = Schemas["AnalyticsAnswer"];
export type AnalyticsCatalogue = Schemas["AnalyticsCatalogue"];
export type AnalyticsPin = Schemas["AnalyticsPin"];
export type AnalyticsResult = Schemas["AnalyticsResult"];
export type DashboardTile = Schemas["DashboardTile"];

/** What a role must allow to ask, to see the dashboards and to pin. */
export const ANALYTICS_PERMISSION: Permission = "analytics.query";

/** The longest question the API takes. */
export const QUESTION_MAX = 500;

/** How many charts one person may pin. */
export const PIN_LIMIT = 8;

/** Where a pin is shown on its own, with the button that unpins it. */
export function pinHref(pinId: string): string {
  return `/app/analytics?pin=${encodeURIComponent(pinId)}`;
}

/** Analytics with the question box focused, holding `question` when there is one. */
export function askHref(question?: string): string {
  const params = new URLSearchParams({ ask: "1" });
  if (question) {
    params.set("q", question.slice(0, QUESTION_MAX));
  }
  return `/app/analytics?${params.toString()}`;
}

/**
 * Up to `count` example questions from the catalogue, taken from each view in
 * turn so no one view fills the row, each question once.
 */
export function exampleQuestions(catalogue: AnalyticsCatalogue, count = 6): string[] {
  const queues = catalogue.views.map((view) => [...view.example_questions]);
  const picked: string[] = [];
  const seen = new Set<string>();
  while (picked.length < count && queues.some((queue) => queue.length > 0)) {
    for (const queue of queues) {
      const question = queue.shift()?.trim();
      if (question && !seen.has(question.toLowerCase()) && picked.length < count) {
        seen.add(question.toLowerCase());
        picked.push(question);
      }
    }
  }
  return picked;
}

/**
 * The steps of an answer as the page shows them while it waits. The answer
 * comes back in one response, so the first three advance on a typical
 * timing; the last starts only when the answer is here.
 */
export const ASK_STEPS = [
  { label: "Writing the SQL", startsAfterMs: 0 },
  { label: "Checking it", startsAfterMs: 1_400 },
  { label: "Running it", startsAfterMs: 2_400 },
  { label: "Drawing the chart", startsAfterMs: null },
] as const;

/** The step the stepper shows `elapsedMs` after asking, while no answer has come back. */
export function waitingStep(elapsedMs: number): number {
  let step = 0;
  ASK_STEPS.forEach(({ startsAfterMs }, index) => {
    if (startsAfterMs !== null && elapsedMs >= startsAfterMs) {
      step = index;
    }
  });
  return step;
}

/** The step shown once the answer is back: the chart is being drawn. */
export const DRAWING_STEP = ASK_STEPS.length - 1;

/**
 * How an answer is drawn: its own chart, or its rows as a table when it came
 * without one. Null when there is nothing to show at all.
 */
export function answerSpec(answer: AnalyticsAnswer): ChartSpec | null {
  if (answer.chart) {
    return answer.chart;
  }
  if (answer.columns.length === 0) {
    return null;
  }
  return { type: "table", title: answer.question.slice(0, 80), x: null, y: [], series: null, unit: null, fallback_reason: null };
}

/** Only an answered question with its SQL and chart can be pinned: a pin runs the same SQL again on every view. */
export function canPin(answer: AnalyticsAnswer): boolean {
  return answer.status === "answered" && Boolean(answer.sql) && answer.chart !== null;
}

/** Notes on how an answer came about, in plain words, for the flags the API set. */
export function answerNotes(answer: AnalyticsAnswer): string[] {
  const notes: string[] = [];
  if (answer.flags.includes("limit_clamped")) {
    notes.push("The query asked for more rows than an answer may return, so it was cut to the limit.");
  }
  if (answer.flags.includes("sensitive")) {
    notes.push("It includes pay figures: share it only with people who may see them.");
  }
  if (answer.flags.includes("question_flagged")) {
    notes.push("The question was noted for review; the answer stays within the analytics views.");
  }
  return notes;
}

/** "No longer available." for the API's "no longer available": a problem as a sentence of its own. */
export function asSentence(text: string): string {
  const trimmed = text.trim();
  if (trimmed === "") {
    return "";
  }
  const capitalised = trimmed[0]!.toUpperCase() + trimmed.slice(1);
  return /[.!?]$/.test(capitalised) ? capitalised : `${capitalised}.`;
}
