import { queryOptions, type QueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { Competency, CompetencyRatings, InterviewKind, Recommendation, Scorecard, ScorecardAggregate, ScorecardSummary } from "@/lib/api/types";
import type { Tone } from "@/lib/performance/labels";
import type { PersonView } from "@/lib/performance/types";

/*
 * Scorecards: what one panelist made of a candidate in one interview. Five
 * fixed competencies rated 1 to 4, a recommendation, and notes. A scorecard
 * is final once submitted, and nobody with an open seat on the application
 * sees anyone else's (so nobody's view anchors theirs): the API decides
 * that, and the pages only say so.
 */

export type { Competency, Recommendation };
export type Score = 1 | 2 | 3 | 4;

export const COMPETENCIES: readonly { key: Competency; label: string; description: string }[] = [
  { key: "role_skills", label: "Role skills", description: "The knowledge and craft the job needs, shown in what they did and said." },
  { key: "problem_solving", label: "Problem solving", description: "How they break a problem down, weigh the options and reach a sound answer." },
  { key: "communication", label: "Communication", description: "How clearly they explain and listen, and how well they fit the words to the listener." },
  { key: "collaboration", label: "Collaboration", description: "How they work with others: sharing, asking for help and handling disagreement." },
  { key: "ownership", label: "Ownership", description: "Whether they take responsibility for outcomes and see the work through." },
];

/** The four points of every competency's scale, measured against the bar for the job. */
export const SCORES: readonly { value: Score; label: string }[] = [
  { value: 1, label: "Below the bar" },
  { value: 2, label: "Close to the bar" },
  { value: 3, label: "Meets the bar" },
  { value: 4, label: "Above the bar" },
];

export const RECOMMENDATIONS: readonly { value: Recommendation; label: string; description: string; tone: Tone }[] = [
  { value: "strong_no", label: "Strong no", description: "I would argue against hiring.", tone: "danger" },
  { value: "no", label: "No", description: "I lean against hiring.", tone: "warning" },
  { value: "yes", label: "Yes", description: "I lean towards hiring.", tone: "success" },
  { value: "strong_yes", label: "Strong yes", description: "I would argue for hiring.", tone: "success" },
];

export function competencyLabel(competency: Competency): string {
  return COMPETENCIES.find((item) => item.key === competency)?.label ?? competency;
}

export function recommendationLabel(recommendation: Recommendation): string {
  return RECOMMENDATIONS.find((item) => item.value === recommendation)?.label ?? recommendation;
}

export function recommendationTone(recommendation: Recommendation): Tone {
  return RECOMMENDATIONS.find((item) => item.value === recommendation)?.tone ?? "neutral";
}

/* ---------------------------------------------------------------- the form */

/** The API keeps at most this many characters of notes. */
export const NOTES_MAX = 4_000;

/** A scorecard being written: nothing is saved until it is submitted. */
export interface ScorecardDraft {
  ratings: Partial<Record<Competency, Score>>;
  recommendation: Recommendation | null;
  notes: string;
}

export type ScorecardField = Competency | "recommendation" | "notes";

export function emptyScorecard(): ScorecardDraft {
  return { ratings: {}, recommendation: null, notes: "" };
}

/** What is wrong with a scorecard before it is sent, field by field; empty when it can go. */
export function scorecardProblems(draft: ScorecardDraft): Partial<Record<ScorecardField, string>> {
  const problems: Partial<Record<ScorecardField, string>> = {};
  for (const { key, label } of COMPETENCIES) {
    if (draft.ratings[key] === undefined) {
      problems[key] = `Rate ${label.toLowerCase()} from 1 to 4.`;
    }
  }
  if (draft.recommendation === null) {
    problems.recommendation = "Choose your recommendation.";
  }
  const notes = draft.notes.trim();
  if (notes === "") {
    problems.notes = "Write what you saw, so the ratings have their reasons.";
  } else if (notes.length > NOTES_MAX) {
    problems.notes = `Keep the notes to ${NOTES_MAX.toLocaleString("en-IN")} characters or fewer.`;
  }
  return problems;
}

/** The field the first problem is about, in the order the form shows them, or null when there is none. */
export function firstScorecardProblem(problems: Partial<Record<ScorecardField, string>>): ScorecardField | null {
  const order: ScorecardField[] = [...COMPETENCIES.map(({ key }) => key), "recommendation", "notes"];
  return order.find((field) => problems[field] !== undefined) ?? null;
}

/** A scorecard as the API takes it. */
export interface ScorecardBody {
  ratings: Record<Competency, Score>;
  recommendation: Recommendation;
  notes: string;
}

/** The draft as the API takes it, with the notes trimmed; null while anything is missing. */
export function scorecardBody(draft: ScorecardDraft): ScorecardBody | null {
  const { role_skills, problem_solving, communication, collaboration, ownership } = draft.ratings;
  if (
    role_skills === undefined ||
    problem_solving === undefined ||
    communication === undefined ||
    collaboration === undefined ||
    ownership === undefined ||
    draft.recommendation === null ||
    Object.keys(scorecardProblems(draft)).length > 0
  ) {
    return null;
  }
  return {
    ratings: { role_skills, problem_solving, communication, collaboration, ownership },
    recommendation: draft.recommendation,
    notes: draft.notes.trim(),
  };
}

/* ---------------------------------------------------------------- the panel's scorecards */

export interface ScorecardView {
  id: string;
  /** Who wrote it; the API sends a name only, so the tile is neutral. */
  interviewer: PersonView;
  /** Which of the application's interviews it is for. */
  interviewKind: InterviewKind;
  ratings: Record<Competency, Score>;
  recommendation: Recommendation;
  notes: string;
  submittedAt: string;
}

/** The panel's view taken together: the mean of each competency and how the recommendations fell. */
export interface AggregateView {
  count: number;
  /** Means to one decimal, 1 to 4. */
  means: Record<Competency, number>;
  recommendations: Record<Recommendation, number>;
}

export interface ScorecardSummaryView {
  /** The scorecards the viewer may see: their own, or every one once their seats are submitted. */
  scorecards: ScorecardView[];
  /** Null while the viewer still has a scorecard to write for this application. */
  aggregate: AggregateView | null;
  hiddenUntilSubmitted: boolean;
  /** Who still has a scorecard to write. */
  awaiting: string[];
}

/** "3.4": a mean to one decimal. */
export function formatMean(mean: number): string {
  return mean.toFixed(1);
}

/** How far along the 4-point scale a mean is, as a percentage for a bar. */
export function meanShare(mean: number): number {
  return Math.min(100, Math.max(0, (mean / 4) * 100));
}

/** "2 strong yes, 1 yes and 1 no", strongest for first; "No recommendations yet." when there are none. */
export function recommendationSummary(counts: Record<Recommendation, number>): string {
  const parts = [...RECOMMENDATIONS]
    .reverse()
    .filter(({ value }) => counts[value] > 0)
    .map(({ value, label }) => `${counts[value]} ${label.toLowerCase()}`);
  if (parts.length === 0) {
    return "No recommendations yet.";
  }
  return parts.length === 1 ? parts[0]! : `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}`;
}

/** "Waiting for Arjun Mehta and Priya Nair."; empty when nobody is still writing. */
export function awaitingText(names: readonly string[]): string {
  if (names.length === 0) {
    return "";
  }
  const list = names.length === 1 ? names[0] : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`;
  return `Waiting for ${list}.`;
}

/* ---------------------------------------------------------------- from the API */

/** A rating as the API sends it (a number from 1 to 4), as one of the four points. */
function asScore(value: number): Score {
  return Math.min(4, Math.max(1, Math.round(value))) as Score;
}

function ratingsOf(ratings: CompetencyRatings): Record<Competency, Score> {
  return {
    role_skills: asScore(ratings.role_skills),
    problem_solving: asScore(ratings.problem_solving),
    communication: asScore(ratings.communication),
    collaboration: asScore(ratings.collaboration),
    ownership: asScore(ratings.ownership),
  };
}

export function toScorecardView(source: Scorecard): ScorecardView {
  return {
    id: source.id,
    interviewer: { id: source.interviewer_id, name: source.interviewer_name, tileColor: "", title: null, department: null },
    interviewKind: source.interview_kind,
    ratings: ratingsOf(source.ratings),
    recommendation: source.recommendation,
    notes: source.notes,
    submittedAt: source.submitted_at,
  };
}

/** The aggregate's means arrive as decimal text ("3.5") and its counts by name; a missing one is none. */
function toAggregateView(source: ScorecardAggregate): AggregateView {
  const mean = (competency: Competency) => Number(source.means[competency] ?? 0) || 0;
  const count = (recommendation: Recommendation) => source.recommendations[recommendation] ?? 0;
  return {
    count: source.count,
    means: {
      role_skills: mean("role_skills"),
      problem_solving: mean("problem_solving"),
      communication: mean("communication"),
      collaboration: mean("collaboration"),
      ownership: mean("ownership"),
    },
    recommendations: { strong_no: count("strong_no"), no: count("no"), yes: count("yes"), strong_yes: count("strong_yes") },
  };
}

export function toScorecardSummaryView(source: ScorecardSummary): ScorecardSummaryView {
  return {
    scorecards: source.scorecards.map(toScorecardView),
    aggregate: source.aggregate && toAggregateView(source.aggregate),
    hiddenUntilSubmitted: source.hidden_until_submitted,
    awaiting: [...source.awaiting],
  };
}

/* ---------------------------------------------------------------- the API */

/** What the panels made of an application, as far as the viewer may see it. */
export function scorecardsOptions(applicationId: string) {
  return queryOptions({
    queryKey: queryKeys.recruiting.scorecards(applicationId),
    queryFn: async ({ signal }) =>
      toScorecardSummaryView(
        await unwrap(api.GET("/recruiting/applications/{application_id}/scorecards", { params: { path: { application_id: applicationId } }, signal })),
      ),
  });
}

/** Submits the viewer's scorecard for an interview; it is final. */
export async function submitScorecard(interviewId: string, body: ScorecardBody, idempotencyKey: string): Promise<ScorecardView> {
  const saved = await unwrap(
    api.POST("/recruiting/interviews/{interview_id}/scorecards", {
      params: { path: { interview_id: interviewId }, header: { "Idempotency-Key": idempotencyKey } },
      body,
    }),
  );
  return toScorecardView(saved);
}

/** After a scorecard went in: every application's scorecards, the interviews (the seat is submitted now) and the boards' cards. */
export async function scorecardsChanged(queryClient: QueryClient): Promise<void> {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.allScorecards }),
    queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.allInterviews }),
    queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.allPipelines }),
  ]);
}
