/*
 * The grade ladder (L1 to L9 in the demo). While the ladder has rows, the
 * API accepts only its grades, so forms offer them as a list; an install
 * without a ladder keeps the free-text field, with the usual grades as
 * suggestions.
 */

/** A rung of the ladder, as GET /grades returns it (ordered by rank). */
export interface GradeOption {
  code: string;
  name: string;
  rank: number;
}

/** Suggested while the ladder is empty: any short label is accepted then. */
export const GRADE_SUGGESTIONS = ["L1", "L2", "L3", "L4", "L5", "L6", "L7", "L8", "L9"] as const;

/** The message for a missing grade; it reads right under a list and under a text box. */
export const GRADE_REQUIRED = "Give their grade, such as L3.";

export interface GradeChoice {
  value: string;
  label: string;
}

/**
 * The ladder as choices, lowest rank first: "L3 · Senior engineer". A
 * current grade that is not on the ladder (set before it existed) stays on
 * offer, marked, so editing other fields never changes it by accident.
 */
export function gradeChoices(grades: readonly GradeOption[], current = ""): GradeChoice[] {
  const choices = [...grades]
    .sort((a, b) => a.rank - b.rank)
    .map((grade) => ({ value: grade.code, label: grade.name && grade.name !== grade.code ? `${grade.code} · ${grade.name}` : grade.code }));
  const kept = current.trim();
  if (kept !== "" && !choices.some((choice) => choice.value === kept)) {
    choices.push({ value: kept, label: `${kept} (not on the ladder)` });
  }
  return choices;
}
