import type { Problem } from "@/lib/problem";

/*
 * A 422 from the API lists each invalid field with a JSON Pointer such as
 * "/body/work_email" or "/body/skills/3". Forms show those messages next to
 * the fields they are about; anything they cannot place goes in one summary.
 */

export interface FieldProblem<Field extends string> {
  field: Field;
  message: string;
}

export interface SortedProblems<Field extends string> {
  /** Messages that belong next to a field of the form. */
  byField: FieldProblem<Field>[];
  /** Messages about something the form has no field for. */
  other: string[];
}

/**
 * Turns the API's name for a body field into the form's own name, or null
 * when the form has no such field. `deeper` holds the rest of the pointer:
 * for "/body/address/city" the field is "address" and `deeper` is ["city"].
 */
export type FieldFor<Field extends string> = (apiField: string, deeper: string[]) => Field | null;

/** Sorts a problem's field errors into those a field can show and the rest. */
export function sortFieldProblems<Field extends string>(problem: Problem, fieldFor: FieldFor<Field>): SortedProblems<Field> {
  const byField: FieldProblem<Field>[] = [];
  const other: string[] = [];
  for (const error of problem.errors ?? []) {
    // "/body/skills/3" → ["body", "skills", "3"]: where it was sent, which field, then any deeper part.
    const [location, apiField, ...deeper] = error.pointer.split("/").filter(Boolean);
    const field = location === "body" && apiField ? fieldFor(apiField, deeper) : null;
    if (field === null) {
      other.push(error.detail);
    } else if (!byField.some((known) => known.field === field)) {
      // One message per field is enough; the first is usually the most useful.
      byField.push({ field, message: error.detail });
    }
  }
  return { byField, other };
}
