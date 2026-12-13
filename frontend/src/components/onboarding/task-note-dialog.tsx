"use client";

import { useState, type FormEvent, type RefObject } from "react";

import { FormDialog } from "@/components/ui/form-dialog";
import { TextAreaField } from "@/components/ui/text-area-field";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";
import { NOTE_MAX, noteProblem, noteValue, type NoteMode } from "@/lib/onboarding/tasks";
import type { TaskView } from "@/lib/onboarding/types";

const COPY: Record<NoteMode, { title: string; description: string; label: string; submit: string; pending: string }> = {
  complete: {
    title: "Complete this task",
    description: "A note is optional: say how it went if that helps whoever reads the checklist next.",
    label: "Note (optional)",
    submit: "Complete task",
    pending: "Completing…",
  },
  skip: {
    title: "Skip this task",
    description: "A skipped task counts as closed. Say why it is not needed: the note stays with the checklist.",
    label: "Why it is not needed",
    submit: "Skip task",
    pending: "Skipping…",
  },
};

export interface TaskNoteDialogProps {
  mode: NoteMode;
  task: TaskView;
  /** Sends the request with the note; rejects with the API's problem. */
  send: (note: string | null) => Promise<unknown>;
  /** Sent: the page refreshes the checklist, closes the dialog and says so. */
  onDone: () => void;
  /** The task changed underneath the dialog: the page reloads it. */
  onStale?: () => void;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/** Completing a task with an optional note, or skipping it with a note saying why. Loaded when first opened. */
export default function TaskNoteDialog({ mode, task, send, onDone, onStale, onClose, returnFocus }: TaskNoteDialogProps) {
  const copy = COPY[mode];
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | undefined>(undefined);
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [sending, setSending] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    // Kept before the await: React clears currentTarget once the handler returns.
    const field = event.currentTarget.elements.namedItem("note");
    const focusNote = () => {
      if (field instanceof HTMLElement) {
        field.focus();
      }
    };
    const problem = noteProblem(mode, note);
    if (problem) {
      setError(problem);
      focusNote();
      return;
    }
    setError(undefined);
    setAlert(null);
    setSending(true);
    try {
      await send(noteValue(note));
      onDone();
    } catch (failure) {
      setAlert(
        explainSaveFailure(failure, {
          fieldFor: (apiField) => (apiField === "note" ? "note" : null),
          showOnField: (_field, message) => {
            setError(message);
            focusNote();
          },
        }),
      );
      if (isStale(failure)) {
        onStale?.();
      }
    } finally {
      setSending(false);
    }
  }

  return (
    <FormDialog
      eyebrow={task.title}
      title={copy.title}
      description={copy.description}
      submitLabel={copy.submit}
      pendingLabel={copy.pending}
      pending={sending}
      alert={alert}
      onSubmit={(event) => void submit(event)}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <TextAreaField
        label={copy.label}
        name="note"
        rows={4}
        value={note}
        onChange={(event) => setNote(event.target.value)}
        hint={`Up to ${NOTE_MAX} characters.`}
        error={error}
      />
    </FormDialog>
  );
}
