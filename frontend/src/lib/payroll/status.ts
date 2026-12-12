import type { RunAction, RunStatus } from "./views";

/*
 * A run's states in words, in the order a run moves through them, and the
 * actions that move it. Only "reopen" goes back (from in review to draft).
 */

export interface RunStep {
  id: RunStatus;
  label: string;
}

/** The six states as the stepper shows them, first to last. */
export const RUN_STEPS: readonly RunStep[] = [
  { id: "draft", label: "Draft" },
  { id: "computing", label: "Computing" },
  { id: "computed", label: "Computed" },
  { id: "in_review", label: "In review" },
  { id: "finalized", label: "Finalized" },
  { id: "paid", label: "Paid" },
];

export const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  draft: "Draft",
  computing: "Computing",
  computed: "Computed",
  in_review: "In review",
  finalized: "Finalized",
  paid: "Paid",
};

export const RUN_STATUS_TONES: Record<RunStatus, "neutral" | "brand" | "warning" | "success"> = {
  draft: "neutral",
  computing: "brand",
  computed: "brand",
  in_review: "warning",
  finalized: "success",
  paid: "success",
};

/** Final runs never change again: their payslips are out. */
export function isFinal(status: RunStatus): boolean {
  return status === "finalized" || status === "paid";
}

/** From Computed on, a run has results to show: its summary, anomalies and payslips. */
export function hasResults(status: RunStatus): boolean {
  return status === "computed" || status === "in_review" || isFinal(status);
}

/** The button for an action; computing again a computed run is a recompute. */
export function actionLabel(action: RunAction, status: RunStatus): string {
  switch (action) {
    case "compute":
      return status === "draft" ? "Compute" : "Recompute";
    case "submit_review":
      return "Submit for review";
    case "finalize":
      return "Finalize";
    case "reopen":
      return "Reopen";
    case "mark_paid":
      return "Mark paid";
  }
}

/** "340 of 1,000 people": how far a compute has got. */
export function progressText(done: number, total: number): string {
  const count = new Intl.NumberFormat("en-IN");
  return `${count.format(done)} of ${count.format(total)} ${total === 1 ? "person" : "people"}`;
}

/** The order the action bar lists a run's steps in. */
export const ACTION_ORDER: readonly RunAction[] = ["compute", "submit_review", "finalize", "reopen", "mark_paid"];

/** The step each state waits for: the action bar draws it as the main button. */
export const NEXT_ACTION: Readonly<Partial<Record<RunStatus, RunAction>>> = {
  draft: "compute",
  computed: "submit_review",
  in_review: "finalize",
  finalized: "mark_paid",
};

/**
 * Why "Submit for review" must wait, or null when it need not: open high
 * anomalies block it (the API refuses with open-anomalies otherwise).
 */
export function submitBlockedReason(openHigh: number): string | null {
  if (openHigh <= 0) {
    return null;
  }
  return openHigh === 1
    ? "1 high anomaly is still open: accept it with a note, or fix it and recompute, before submitting."
    : `${openHigh} high anomalies are still open: accept them with a note, or fix them and recompute, before submitting.`;
}

/** Why anomalies cannot be accepted in this state, or null when they can (only a computed run takes notes). */
export function acceptBlockedReason(status: RunStatus): string | null {
  switch (status) {
    case "computed":
      return null;
    case "in_review":
      return "The run is in review. Reopen it to accept more anomalies.";
    case "finalized":
    case "paid":
      return "The run is final: its anomalies stay as they were.";
    default:
      return "Anomalies can be accepted once the run is computed.";
  }
}

/** What the action bar says when it has no step to offer. */
export function idleText(status: RunStatus): string {
  switch (status) {
    case "computing":
      return "Computing. This page follows along; nothing to do until it finishes.";
    case "in_review":
      return "Waiting for a second HR user to finalize it.";
    case "finalized":
      return "Finalized: the payslips are out.";
    case "paid":
      return "Paid. This run is closed.";
    default:
      return "Nothing to do here for now.";
  }
}

/** The submit and reopen notes' limits, as the API takes them. */
export const STEP_NOTE_MIN = 3;
export const STEP_NOTE_MAX = 500;

/** What is wrong with a step's note, or null; the submit note may stay empty, the reopen note may not. */
export function stepNoteProblem(note: string, required: boolean): string | null {
  const length = note.trim().length;
  if (length === 0) {
    return required ? "Say why the run is reopened. It goes on record with the withdrawn approval." : null;
  }
  if (length < STEP_NOTE_MIN) {
    return required ? `Write at least ${STEP_NOTE_MIN} characters.` : `Write at least ${STEP_NOTE_MIN} characters, or leave the note out.`;
  }
  return length > STEP_NOTE_MAX ? `Keep the note to ${STEP_NOTE_MAX} characters.` : null;
}
