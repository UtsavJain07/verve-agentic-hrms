import type { Problem } from "@/lib/problem";
import { sortFieldProblems } from "@/lib/forms/problem-fields";

/*
 * Editing a proposed change before approving it. The card lists which of
 * the action's arguments may change (`editable`); each kind of argument gets
 * the control that fits it, and the browser checks the same limits as the
 * API before anything is sent. The API checks again (the tool's own model,
 * the asker's permission, the balance and the calendar) and answers a 422
 * whose pointers name the arguments, shown next to their fields.
 */

export type FieldKind = "leave-type" | "date" | "half" | "time" | "text" | "work-mode" | "decision" | "line";

export interface EditField {
  name: string;
  label: string;
  kind: FieldKind;
  /** May stay empty. */
  optional: boolean;
}

/** The free text the tools take: a reason or a note, at most 200 characters. */
export const FREE_TEXT_MAX = 200;
export const REASON_MIN = 3;

const KNOWN_FIELDS: Record<string, Omit<EditField, "name">> = {
  leave_type: { label: "Leave type", kind: "leave-type", optional: false },
  start: { label: "First day", kind: "date", optional: false },
  end: { label: "Last day", kind: "date", optional: false },
  start_half: { label: "On the first day", kind: "half", optional: true },
  end_half: { label: "On the last day", kind: "half", optional: true },
  reason: { label: "Reason", kind: "text", optional: false },
  work_date: { label: "Day", kind: "date", optional: false },
  check_in: { label: "Checked in at", kind: "time", optional: false },
  check_out: { label: "Checked out at", kind: "time", optional: false },
  mode: { label: "Worked from", kind: "work-mode", optional: true },
  decision: { label: "Decision", kind: "decision", optional: false },
  note: { label: "Note", kind: "text", optional: true },
};

/** The choices of the select fields, in words. */
export const HALF_CHOICES: Record<"start_half" | "end_half", { value: string; label: string }[]> = {
  start_half: [
    { value: "first", label: "The whole day" },
    { value: "second", label: "From the afternoon" },
  ],
  end_half: [
    { value: "second", label: "The whole day" },
    { value: "first", label: "Until lunch" },
  ],
};
export const WORK_MODE_CHOICES = [
  { value: "office", label: "The office" },
  { value: "wfh", label: "Home" },
] as const;
export const DECISION_CHOICES = [
  { value: "approve", label: "Approve" },
  { value: "reject", label: "Reject" },
] as const;

function wordsOf(name: string): string {
  const words = name.replace(/_/g, " ").trim();
  return `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}

/** The fields of an edit, in the order the card lists them. */
export function editFields(editable: readonly string[]): EditField[] {
  return editable.map((name) => ({ name, ...(KNOWN_FIELDS[name] ?? { label: wordsOf(name), kind: "line", optional: true }) }));
}

/** The values to start from: the action's arguments as text, empty where an argument is missing. */
export function initialValues(fields: readonly EditField[], args: Readonly<Record<string, unknown>> | null): Record<string, string> {
  return Object.fromEntries(
    fields.map((field) => {
      const value = args?.[field.name];
      return [field.name, typeof value === "string" || typeof value === "number" ? String(value) : ""];
    }),
  );
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const CLOCK = /^([01]\d|2[0-3]):[0-5]\d$/;

function isDate(value: string): boolean {
  return ISO_DATE.test(value) && !Number.isNaN(Date.parse(`${value}T00:00:00Z`)) && new Date(`${value}T00:00:00Z`).toISOString().startsWith(value);
}

function fieldProblem(field: EditField, value: string): string | null {
  if (value === "") {
    return field.optional ? null : `Enter ${field.label.toLowerCase()}.`;
  }
  switch (field.kind) {
    case "date":
      return isDate(value) ? null : "Enter a date such as 2026-10-29.";
    case "time":
      return CLOCK.test(value) ? null : "Enter a time such as 09:30.";
    case "text":
      if (field.name === "reason" && value.trim().length < REASON_MIN) {
        return `Write at least ${REASON_MIN} characters.`;
      }
      return value.length > FREE_TEXT_MAX ? `Keep it to ${FREE_TEXT_MAX} characters.` : null;
    default:
      return null;
  }
}

/** What is wrong with the values, by field name; empty when they can be sent. */
export function validateEdit(fields: readonly EditField[], values: Readonly<Record<string, string>>): Record<string, string> {
  const problems: Record<string, string> = {};
  for (const field of fields) {
    const problem = fieldProblem(field, values[field.name] ?? "");
    if (problem) {
      problems[field.name] = problem;
    }
  }
  const names = new Set(fields.map((field) => field.name));
  const { start, end, check_in: checkIn, check_out: checkOut } = values;
  if (names.has("end") && !problems.end && !problems.start && start && end && end < start) {
    problems.end = "The last day comes on or after the first day.";
  }
  if (names.has("check_out") && !problems.check_out && !problems.check_in && checkIn && checkOut && checkOut <= checkIn) {
    problems.check_out = "Checking out comes after checking in.";
  }
  return problems;
}

/** The arguments to send: the action's own, with the edited fields in place (an emptied optional field is left out). */
export function editedArgs(args: Readonly<Record<string, unknown>> | null, fields: readonly EditField[], values: Readonly<Record<string, string>>): Record<string, unknown> {
  const next: Record<string, unknown> = { ...(args ?? {}) };
  for (const field of fields) {
    const value = (values[field.name] ?? "").trim();
    if (value === "") {
      delete next[field.name];
    } else {
      next[field.name] = field.kind === "text" ? (values[field.name] ?? "").trim() : value;
    }
  }
  return next;
}

/**
 * The API's messages about the arguments of the decision at `index` of the
 * batch (pointers "/body/decisions/<index>/args/<field>"), by field, and the
 * rest as sentences.
 */
export function argsProblems(problem: Problem, index: number): { byField: Record<string, string>; other: string[] } {
  const { byField, other } = sortFieldProblems(problem, (apiField, deeper) => {
    const [at, part, field] = deeper;
    return apiField === "decisions" && at === String(index) && part === "args" && field ? field : null;
  });
  return { byField: Object.fromEntries(byField.map(({ field, message }) => [field, message])), other };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

interface CardLike {
  id: string;
  ordinal: number;
  tool: string;
}

/**
 * The arguments an edit starts from: the card's own (the edited ones once
 * edited), else, when the card's are empty, those of the tool call that
 * proposed it (the first card of a tool matches its first call, and so on);
 * null when neither is known.
 */
export function actionArgs(card: CardLike, cards: readonly CardLike[], calls: readonly { tool: string; args: Record<string, unknown> }[]): Record<string, unknown> | null {
  const own: unknown = "args" in card ? card.args : undefined;
  if (isRecord(own) && Object.keys(own).length > 0) {
    return own;
  }
  const sameTool = cards.filter((other) => other.tool === card.tool).sort((a, b) => a.ordinal - b.ordinal);
  const position = sameTool.findIndex((other) => other.id === card.id);
  return calls.filter((call) => call.tool === card.tool)[position]?.args ?? null;
}
