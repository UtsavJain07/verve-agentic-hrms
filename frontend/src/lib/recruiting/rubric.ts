import type { components } from "@/lib/api/schema";
import { z } from "@/lib/zod";

/*
 * A job's screening rubric: four to eight criteria whose weights add up to
 * 100. HR drafts one (with AI or by hand), edits it while it is a draft and
 * sends it for approval; another HR person approves it, and only an approved
 * revision is used to screen applicants.
 */

type Schemas = components["schemas"];
export type Rubric = Schemas["Rubric"];
export type RubricView = Schemas["RubricView"];
export type RubricRevision = Schemas["RubricRevision"];
export type RubricCriterion = Schemas["RubricCriterion"];
export type RubricCriterionIn = Schemas["RubricCriterionIn"];
export type RubricStatus = Schemas["RubricStatus"];

export const MIN_CRITERIA = 4;
export const MAX_CRITERIA = 8;
/** What the weights always add up to. */
export const WEIGHT_TOTAL = 100;
/** The smallest weight a criterion can have: every criterion counts for something. */
export const MIN_WEIGHT = 1;
/** How far one arrow key press moves a weight slider. */
export const WEIGHT_STEP = 5;
export const NAME_MIN = 2;
export const NAME_MAX = 60;
export const DESCRIPTION_MIN = 10;
export const DESCRIPTION_MAX = 300;
/** A new rubric written by hand starts with this many empty criteria. */
export const NEW_RUBRIC_ROWS = 5;

export const RUBRIC_STATUS_LABELS: Record<RubricStatus, string> = {
  draft: "Draft",
  pending_approval: "Waiting for approval",
  approved: "Approved",
  rejected: "Rejected",
  superseded: "Superseded",
};

export const RUBRIC_STATUS_TONES: Record<RubricStatus, "neutral" | "warning" | "success" | "danger"> = {
  draft: "neutral",
  pending_approval: "warning",
  approved: "success",
  rejected: "danger",
  superseded: "neutral",
};

/** "Revision 2". */
export function revisionLabel(revision: number): string {
  return `Revision ${revision}`;
}

/* Weights */

/** The sum of `weights`. */
export function weightTotal(weights: readonly number[]): number {
  return weights.reduce((sum, weight) => sum + weight, 0);
}

/**
 * Shares `total` whole units among parts in proportion to `basis`, by the
 * largest remainder: each part gets the whole part of its share, and the
 * units left over go to the largest fractions (the earlier part on a tie).
 * An all-zero basis shares evenly.
 */
export function shareByLargestRemainder(basis: readonly number[], total: number): number[] {
  if (basis.length === 0) {
    return [];
  }
  const sum = weightTotal(basis);
  const exact = basis.map((part) => (sum > 0 ? (part * total) / sum : total / basis.length));
  const shares = exact.map(Math.floor);
  const order = exact.map((value, index) => ({ index, fraction: value - Math.floor(value) })).sort((a, b) => b.fraction - a.fraction || a.index - b.index);
  let left = total - weightTotal(shares);
  for (let turn = 0; left > 0; turn += 1, left -= 1) {
    const target = order[turn % order.length];
    if (target) {
      shares[target.index] = (shares[target.index] ?? 0) + 1;
    }
  }
  return shares;
}

/**
 * Shares `total` among parts so that each gets at least MIN_WEIGHT: the
 * minimum first, then the rest in proportion to `basis`.
 */
function shareWithMinimum(basis: readonly number[], total: number): number[] {
  const rest = total - basis.length * MIN_WEIGHT;
  return shareByLargestRemainder(basis, rest).map((share) => share + MIN_WEIGHT);
}

/** The most one of `count` criteria can weigh, leaving the minimum for every other one. */
export function maxWeight(count: number): number {
  return WEIGHT_TOTAL - (count - 1) * MIN_WEIGHT;
}

/** `value` as a whole weight one of `count` criteria can have. */
export function clampWeight(value: number, count: number): number {
  const whole = Number.isFinite(value) ? Math.round(value) : MIN_WEIGHT;
  return Math.min(maxWeight(count), Math.max(MIN_WEIGHT, whole));
}

/**
 * The weights after criterion `index` is set to `value`: the others share
 * what is left of 100 in proportion to their weights, so the total stays 100
 * and their balance among themselves stays as it was.
 */
export function rebalanceWeights(weights: readonly number[], index: number, value: number): number[] {
  if (index < 0 || index >= weights.length) {
    return [...weights];
  }
  const own = clampWeight(value, weights.length);
  const others = weights.filter((_, position) => position !== index);
  const shared = shareWithMinimum(others, WEIGHT_TOTAL - own);
  const result = [...shared];
  result.splice(index, 0, own);
  return result;
}

/** `count` weights as equal as whole numbers allow, adding up to 100. */
export function evenWeights(count: number): number[] {
  return shareByLargestRemainder(
    Array.from({ length: count }, () => 1),
    WEIGHT_TOTAL,
  );
}

/** The weights after a criterion is added at the end: it gets an even share, and the others make room in proportion. */
export function weightsAfterAdding(weights: readonly number[]): number[] {
  const count = weights.length + 1;
  const share = Math.round(WEIGHT_TOTAL / count);
  return rebalanceWeights([...weights, share], weights.length, share);
}

/** The weights after criterion `index` is removed: its weight goes to the others in proportion. */
export function weightsAfterRemoving(weights: readonly number[], index: number): number[] {
  const others = weights.filter((_, position) => position !== index);
  return others.length === 0 ? [] : shareWithMinimum(others, WEIGHT_TOTAL);
}

/** `items` with the one at `from` moved to `to`. */
export function moveItem<T>(items: readonly T[], from: number, to: number): T[] {
  const result = [...items];
  if (from < 0 || from >= result.length || to < 0 || to >= result.length) {
    return result;
  }
  const [item] = result.splice(from, 1);
  if (item !== undefined) {
    result.splice(to, 0, item);
  }
  return result;
}

/* The editor's form */

/** One criterion as the editor holds it; `id` is null until the API has given it one. */
export interface CriterionRow {
  id: string | null;
  name: string;
  description: string;
  weight: number;
  mustHave: boolean;
}

const criterionRowSchema = z.object({
  id: z.string().nullable(),
  name: z
    .string()
    .trim()
    .min(NAME_MIN, `Give the criterion a name of at least ${NAME_MIN} characters.`)
    .max(NAME_MAX, `Keep the name to ${NAME_MAX} characters.`),
  description: z
    .string()
    .trim()
    .min(DESCRIPTION_MIN, `Say what evidence of it looks like, in at least ${DESCRIPTION_MIN} characters.`)
    .max(DESCRIPTION_MAX, `Keep the description to ${DESCRIPTION_MAX} characters.`),
  weight: z
    .number({ error: "Give a weight from 1 to 100." })
    .int("Weights are whole numbers.")
    .min(MIN_WEIGHT, "Every criterion weighs at least 1.")
    .max(WEIGHT_TOTAL, "A weight is at most 100."),
  mustHave: z.boolean(),
});

/** The criteria a rubric can be saved with: 4 to 8, names unique ignoring case, weights adding up to 100. */
export const rubricFormSchema = z
  .object({
    criteria: z
      .array(criterionRowSchema)
      .min(MIN_CRITERIA, `A rubric has at least ${MIN_CRITERIA} criteria.`)
      .max(MAX_CRITERIA, `A rubric has at most ${MAX_CRITERIA} criteria.`),
  })
  .superRefine((form, context) => {
    const total = weightTotal(form.criteria.map((row) => row.weight));
    if (total !== WEIGHT_TOTAL) {
      context.addIssue({ code: "custom", path: ["criteria"], message: `The weights add up to ${total}; they must add up to ${WEIGHT_TOTAL}.` });
    }
    const seen = new Set<string>();
    form.criteria.forEach((row, index) => {
      const name = row.name.trim().toLocaleLowerCase();
      if (name !== "" && seen.has(name)) {
        context.addIssue({ code: "custom", path: ["criteria", index, "name"], message: "Another criterion has this name." });
      }
      seen.add(name);
    });
  });

export type RubricFormValues = z.infer<typeof rubricFormSchema>;

/** The editor's rows for saved criteria. */
export function rubricFormFor(criteria: readonly RubricCriterion[]): RubricFormValues {
  return {
    criteria: criteria.map((criterion) => ({
      id: criterion.id,
      name: criterion.name,
      description: criterion.description,
      weight: criterion.weight,
      mustHave: criterion.must_have,
    })),
  };
}

/** An empty criterion row with `weight`. */
export function emptyCriterionRow(weight: number): CriterionRow {
  return { id: null, name: "", description: "", weight, mustHave: false };
}

/** A rubric to write by hand: five empty criteria weighing 20 each. */
export function emptyRubricForm(): RubricFormValues {
  return { criteria: evenWeights(NEW_RUBRIC_ROWS).map(emptyCriterionRow) };
}

/** The API's body for the editor's criteria, in order, names and descriptions trimmed. */
export function rubricBody(values: RubricFormValues): { criteria: RubricCriterionIn[] } {
  return {
    criteria: values.criteria.map((row) => ({
      ...(row.id === null ? {} : { id: row.id }),
      name: row.name.trim(),
      description: row.description.trim(),
      weight: row.weight,
      must_have: row.mustHave,
    })),
  };
}

/* What the rubric page shows */

/**
 * Where a job's rubric stands, for the page: nothing yet, a draft being
 * edited, a revision waiting for approval, or only an approved one.
 */
export type RubricStage =
  | { kind: "none"; lastRejected: RubricRevision | null }
  | { kind: "draft"; rubric: Rubric }
  | { kind: "pending"; rubric: Rubric }
  | { kind: "approved"; rubric: Rubric; lastRejected: RubricRevision | null };

/** The newest revision of the history if it was rejected (and nothing newer is open), else null. */
function lastRejectedOf(view: RubricView): RubricRevision | null {
  const newest = [...view.history].sort((a, b) => b.revision - a.revision)[0];
  return newest?.status === "rejected" ? newest : null;
}

export function rubricStage(view: RubricView): RubricStage {
  if (view.open) {
    return view.open.status === "pending_approval" ? { kind: "pending", rubric: view.open } : { kind: "draft", rubric: view.open };
  }
  if (view.approved) {
    return { kind: "approved", rubric: view.approved, lastRejected: lastRejectedOf(view) };
  }
  return { kind: "none", lastRejected: lastRejectedOf(view) };
}

/** The view with `rubric` in its place: the open revision, or the approved one once it is approved. */
export function withRubric(view: RubricView, rubric: Rubric): RubricView {
  const history = [
    { id: rubric.id, revision: rubric.revision, status: rubric.status, drafted_by_ai: rubric.drafted_by_ai, created_at: historyCreatedAt(view, rubric), decided_at: rubric.decided_at },
    ...view.history.filter((revision) => revision.id !== rubric.id),
  ].sort((a, b) => b.revision - a.revision);
  const open = rubric.status === "draft" || rubric.status === "pending_approval" ? rubric : view.open?.id === rubric.id ? null : view.open;
  const approved = rubric.status === "approved" ? rubric : view.approved;
  return { ...view, open, approved, history };
}

function historyCreatedAt(view: RubricView, rubric: Rubric): string {
  return view.history.find((revision) => revision.id === rubric.id)?.created_at ?? rubric.submitted_at ?? new Date().toISOString();
}

/** "3 criteria, 1 must-have" style summary of a rubric. */
export function criteriaSummary(criteria: readonly Pick<RubricCriterion, "must_have">[]): string {
  const mustHaves = criteria.filter((criterion) => criterion.must_have).length;
  const count = `${criteria.length} ${criteria.length === 1 ? "criterion" : "criteria"}`;
  return mustHaves === 0 ? count : `${count}, ${mustHaves} ${mustHaves === 1 ? "must-have" : "must-haves"}`;
}
