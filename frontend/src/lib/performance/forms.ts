import { z } from "@/lib/zod";

import { DECIMAL_INPUT } from "./progress";
import type { GoalStatus, GoalView, PersonView, Rating } from "./types";

/*
 * The goal drawer's and the review form's checks. The limits are the API's
 * own (titles 3–140 characters, descriptions up to 2,000, review text
 * 20–5,000), so the forms rarely accept what the API would refuse.
 */

export const REVIEW_TEXT_MIN = 20;
export const REVIEW_TEXT_MAX = 5_000;

/** What is wrong with a review before it is sent, field by field; empty when it can go. */
export function reviewProblems(rating: Rating | null, text: string): { rating?: string; text?: string } {
  const problems: { rating?: string; text?: string } = {};
  if (rating === null) {
    problems.rating = "Choose a rating.";
  }
  const length = text.trim().length;
  if (length < REVIEW_TEXT_MIN) {
    problems.text = `Write at least ${REVIEW_TEXT_MIN} characters, so the rating has its reasons.`;
  } else if (length > REVIEW_TEXT_MAX) {
    problems.text = `Keep this to ${REVIEW_TEXT_MAX.toLocaleString("en-IN")} characters or fewer.`;
  }
  return problems;
}

const decimalField = (whenEmpty: string) =>
  z.string().trim().min(1, whenEmpty).regex(DECIMAL_INPUT, "Enter a number with at most two decimals, such as 12.5.");

const keyResultRow = z
  .object({
    /** Set for key results that already exist; new rows have none. */
    id: z.string().nullable(),
    title: z.string().trim().min(3, "Name the key result in at least 3 characters.").max(140, "Keep this to 140 characters or fewer."),
    start: decimalField("Enter where it starts."),
    target: decimalField("Enter the target."),
    unit: z.string().trim().max(16, "Keep the unit to 16 characters or fewer."),
  })
  .refine((row) => row.start === "" || row.target === "" || Number(row.start) !== Number(row.target), {
    path: ["target"],
    message: "The target must differ from the start.",
  });

export const goalFormSchema = z.object({
  /** Whose goal it is: the viewer, one of their reports or, for HR, anyone. Fixed once the goal exists. */
  employee_id: z.string().min(1, "Choose whose goal this is."),
  title: z.string().trim().min(3, "Name the goal in at least 3 characters.").max(140, "Keep this to 140 characters or fewer."),
  description: z.string().trim().max(2_000, "Keep this to 2,000 characters or fewer."),
  /** "" for a goal outside any cycle. */
  cycle_id: z.string(),
  /** "" for no due date. */
  due_on: z.union([z.literal(""), z.iso.date("Enter a date, or leave it empty.")]),
  status: z.enum(["active", "done", "dropped"]),
  key_results: z.array(keyResultRow).max(10, "A goal has at most ten key results."),
});

export type GoalFormInput = z.input<typeof goalFormSchema>;
export type GoalFormValues = z.output<typeof goalFormSchema>;
export type KeyResultRow = GoalFormValues["key_results"][number];

export const GOAL_STATUSES: readonly GoalStatus[] = ["active", "done", "dropped"];

export function emptyKeyResultRow(): GoalFormInput["key_results"][number] {
  return { id: null, title: "", start: "0", target: "", unit: "" };
}

/** A new goal's form for `ownerId`, in `cycleId` (or no cycle), with one key result to fill in. */
export function emptyGoalForm(ownerId: string, cycleId: string | null): GoalFormInput {
  return {
    employee_id: ownerId,
    title: "",
    description: "",
    cycle_id: cycleId ?? "",
    due_on: "",
    status: "active",
    key_results: [emptyKeyResultRow()],
  };
}

/** The form filled in from an existing goal. */
export function goalFormFor(goal: GoalView): GoalFormInput {
  return {
    employee_id: goal.owner.id,
    title: goal.title,
    description: goal.description ?? "",
    cycle_id: goal.cycleId ?? "",
    due_on: goal.dueOn ?? "",
    status: goal.status,
    key_results: goal.keyResults.map((keyResult) => ({
      id: keyResult.id,
      title: keyResult.title,
      start: String(keyResult.start),
      target: String(keyResult.target),
      unit: keyResult.unit ?? "",
    })),
  };
}

/** The goal's own fields as the API takes them (key results are sent one by one). */
export function goalFields(values: GoalFormValues): { title: string; description: string | null; cycle_id: string | null; due_on: string | null } {
  return {
    title: values.title,
    description: values.description === "" ? null : values.description,
    cycle_id: values.cycle_id === "" ? null : values.cycle_id,
    due_on: values.due_on === "" ? null : values.due_on,
  };
}

/** A new goal as the API takes it: whose it is and its own fields (it starts active). */
export function goalCreateFields(values: GoalFormValues): ReturnType<typeof goalFields> & { employee_id: string } {
  return { employee_id: values.employee_id, ...goalFields(values) };
}

/** A key result row as the API takes it; a new one starts at its start value. */
export function keyResultFields(row: KeyResultRow): { title: string; start_value: string; target_value: string; unit: string | null } {
  return { title: row.title, start_value: row.start, target_value: row.target, unit: row.unit === "" ? null : row.unit };
}

/** The entries of `after` whose values differ from `before`. */
function changed<T extends Record<string, unknown>>(before: T, after: T): Partial<T> {
  return Object.fromEntries(Object.entries(after).filter(([key, value]) => before[key] !== value)) as Partial<T>;
}

export type KeyResultFields = ReturnType<typeof keyResultFields>;

/** A new key result to create: its row in the form (to show the API's complaints there) and its fields. */
export interface NewKeyResult {
  index: number;
  fields: KeyResultFields;
}

/** An existing key result whose fields changed: its row, id and version (for If-Match), and what changed. */
export interface KeyResultChange {
  index: number;
  id: string;
  version: number;
  patch: Partial<KeyResultFields>;
}

/**
 * What saving the drawer must send: the goal's changed fields, the new key
 * results, and the existing ones whose fields changed. Unchanged parts are
 * left out, so the audit log records only what someone actually changed.
 */
export function goalChanges(goal: GoalView, values: GoalFormValues) {
  const before = { title: goal.title, description: goal.description, cycle_id: goal.cycleId, due_on: goal.dueOn, status: goal.status };
  const goalPatch = changed<typeof before>(before, { ...goalFields(values), status: values.status });

  const created: NewKeyResult[] = values.key_results.flatMap((row, index) => (row.id === null ? [{ index, fields: keyResultFields(row) }] : []));
  const updated: KeyResultChange[] = values.key_results.flatMap((row, index) => {
    const existing = goal.keyResults.find((keyResult) => keyResult.id === row.id);
    if (!existing) {
      return [];
    }
    const fields = keyResultFields(row);
    const patch = changed(
      { title: existing.title, start_value: existing.start, target_value: existing.target, unit: existing.unit },
      { title: fields.title, start_value: Number(fields.start_value), target_value: Number(fields.target_value), unit: fields.unit },
    );
    // Numbers are compared as numbers ("10.0" is 10) but sent as the text that was typed.
    const sent: KeyResultChange["patch"] = {
      ...("title" in patch && { title: fields.title }),
      ...("start_value" in patch && { start_value: fields.start_value }),
      ...("target_value" in patch && { target_value: fields.target_value }),
      ...("unit" in patch && { unit: fields.unit }),
    };
    return Object.keys(sent).length > 0 ? [{ index, id: existing.id, version: existing.version, patch: sent }] : [];
  });
  return { goal: goalPatch, created, updated };
}

export type GoalPatch = ReturnType<typeof goalChanges>["goal"];
export type GoalCreateFields = ReturnType<typeof goalCreateFields>;

/** What the API answers a save with: enough to send the next change with the right If-Match. */
export interface SavedRecord {
  id: string;
  version: number;
}

/*
 * A save of the drawer can take several requests (the goal, then each key
 * result), and any of them can fail. The drawer keeps what the API already
 * has as a GoalView and diffs the form against it, so trying again sends only
 * what is still missing: never a second copy of a goal or key result.
 */

/** A goal the API has just created from `values`, as the drawer's record of it. */
export function createdGoalView(values: GoalFormValues, owner: PersonView, saved: SavedRecord): GoalView {
  const fields = goalFields(values);
  return {
    id: saved.id,
    owner,
    title: fields.title,
    description: fields.description,
    status: "active",
    dueOn: fields.due_on,
    cycleId: fields.cycle_id,
    cycleName: null,
    progress: 0,
    keyResults: [],
    // Whoever just created it may edit it: the API let them.
    canEdit: true,
    version: saved.version,
  };
}

/** The goal after the API accepted `patch`. */
export function withGoalPatch(goal: GoalView, patch: GoalPatch, version: number): GoalView {
  return {
    ...goal,
    ...(patch.title !== undefined && { title: patch.title }),
    ...("description" in patch && { description: patch.description ?? null }),
    ...("cycle_id" in patch && { cycleId: patch.cycle_id ?? null }),
    ...("due_on" in patch && { dueOn: patch.due_on ?? null }),
    ...(patch.status !== undefined && { status: patch.status }),
    version,
  };
}

/** The goal after the API created a key result from `fields`; a new key result stands at its start. */
export function withNewKeyResult(goal: GoalView, fields: KeyResultFields, saved: SavedRecord): GoalView {
  const start = Number(fields.start_value);
  return {
    ...goal,
    keyResults: [
      ...goal.keyResults,
      { id: saved.id, title: fields.title, start, target: Number(fields.target_value), current: start, unit: fields.unit, progress: 0, version: saved.version },
    ],
  };
}

/** The goal after the API accepted a change to one of its key results. */
export function withKeyResultChange(goal: GoalView, change: KeyResultChange, version: number): GoalView {
  const { patch } = change;
  return {
    ...goal,
    keyResults: goal.keyResults.map((keyResult) =>
      keyResult.id === change.id
        ? {
            ...keyResult,
            ...(patch.title !== undefined && { title: patch.title }),
            ...(patch.start_value !== undefined && { start: Number(patch.start_value) }),
            ...(patch.target_value !== undefined && { target: Number(patch.target_value) }),
            ...("unit" in patch && { unit: patch.unit ?? null }),
            version,
          }
        : keyResult,
    ),
  };
}

type GoalField = "employee_id" | "title" | "description" | "cycle_id" | "due_on" | "status";
type KeyResultField = "title" | "start" | "target" | "unit";

const GOAL_FIELDS: ReadonlySet<string> = new Set<GoalField>(["employee_id", "title", "description", "cycle_id", "due_on", "status"]);
const KEY_RESULT_FIELDS: ReadonlyMap<string, KeyResultField> = new Map<string, KeyResultField>([
  ["title", "title"],
  ["start_value", "start"],
  ["target_value", "target"],
  ["unit", "unit"],
]);

/** The drawer's field for a field the API named in a goal request, or null when the drawer has none. */
export function goalFieldFor(apiField: string): GoalField | null {
  return GOAL_FIELDS.has(apiField) ? (apiField as GoalField) : null;
}

/** The field of a key-result row for a field the API named in a key-result request, or null. */
export function keyResultFieldFor(apiField: string): KeyResultField | null {
  return KEY_RESULT_FIELDS.get(apiField) ?? null;
}
