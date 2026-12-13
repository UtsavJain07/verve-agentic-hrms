/*
 * The note that goes with closing a task. Completing takes an optional note;
 * skipping needs one, saying why the task is not needed.
 */

export const NOTE_MAX = 500;

export type NoteMode = "complete" | "skip";

/** What is wrong with `note` for `mode`, or null when it can be sent. */
export function noteProblem(mode: NoteMode, note: string): string | null {
  const text = note.trim();
  if (mode === "skip" && text === "") {
    return "Say why this task is not needed.";
  }
  if (text.length > NOTE_MAX) {
    return `Keep the note to ${NOTE_MAX} characters or fewer.`;
  }
  return null;
}

/** The note as the request carries it: null when there is none. */
export function noteValue(note: string): string | null {
  const text = note.trim();
  return text === "" ? null : text;
}
