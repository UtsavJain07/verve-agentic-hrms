import { redirectToSignIn } from "@/lib/auth/sign-in-redirect";
import { ProblemError } from "@/lib/problem";

import { sortFieldProblems, type FieldFor } from "./problem-fields";

/*
 * What a form shows when saving fails. Problems about one field go next to
 * that field; everything else becomes one alert in plain words. The rules are
 * the same for every form that writes to the API, so they live here.
 */

export interface SaveAlert {
  title: string;
  detail: string;
}

export interface SaveFailureOptions<Field extends string> {
  /** The form's field for an API body field, or null when the form has none. */
  fieldFor: FieldFor<Field>;
  /** Shows `message` on `field`; `first` is true for the first one, which should take focus. */
  showOnField: (field: Field, message: string, first: boolean) => void;
  /** Where a 409 (a clash with another record) belongs, with what to say there. */
  conflict?: { field: Field; message: string };
}

const STALE: SaveAlert = {
  title: "Someone else saved first",
  detail: "This record changed while you were editing. It has been reloaded: check it and save again.",
};

/** Turns a failed save into field messages (through `showOnField`) and, when needed, one alert. */
export function explainSaveFailure<Field extends string>(error: unknown, options: SaveFailureOptions<Field>): SaveAlert | null {
  if (!(error instanceof ProblemError)) {
    return { title: "Nothing was saved", detail: "Something unexpected went wrong. Try again in a moment." };
  }
  const { problem } = error;
  if (problem.status === 401) {
    redirectToSignIn();
    return { title: "Your session has ended", detail: "Taking you to the sign-in page." };
  }
  if (problem.status === 412 || problem.status === 428) {
    return STALE;
  }
  if (problem.type.endsWith(":idempotency-key-reuse")) {
    return {
      title: "This may already be saved",
      detail: "An earlier attempt with different details went through. Close this form and check before trying again.",
    };
  }
  if (problem.status === 409 && options.conflict) {
    options.showOnField(options.conflict.field, options.conflict.message, true);
    return null;
  }
  if (problem.status === 422 && problem.errors && problem.errors.length > 0) {
    const { byField, other } = sortFieldProblems(problem, options.fieldFor);
    byField.forEach(({ field, message }, index) => options.showOnField(field, message, index === 0));
    return other.length > 0 ? { title: "Some details need another look", detail: other.join(" ") } : null;
  }
  return { title: problem.title, detail: problem.detail ?? "Try again in a moment." };
}

/** True when a failure means the record changed underneath the form, so the page should reload it. */
export function isStale(error: unknown): boolean {
  return error instanceof ProblemError && (error.problem.status === 412 || error.problem.status === 428);
}
