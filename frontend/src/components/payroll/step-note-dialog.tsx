"use client";

import { useState, type FormEvent, type RefObject } from "react";

import { FormDialog } from "@/components/ui/form-dialog";
import { TextAreaField } from "@/components/ui/text-area-field";
import type { SaveAlert } from "@/lib/forms/save-failure";
import { periodLabel } from "@/lib/payroll/period";
import { STEP_NOTE_MAX, stepNoteProblem } from "@/lib/payroll/status";

/** The two steps that take a note: submitting for review (optional) and reopening (required). */
export type NoteStep = "submit_review" | "reopen";

const WORDS: Record<NoteStep, { title: (label: string) => string; description: string; field: string; submit: string; pending: string }> = {
  submit_review: {
    title: (label) => `Submit ${label} for review`,
    description: "A second HR user finalizes it from their approvals inbox; whoever computed or submitted it cannot.",
    field: "Note for the finalizer (optional)",
    submit: "Submit for review",
    pending: "Submitting…",
  },
  reopen: {
    title: (label) => `Reopen ${label}`,
    description: "The run goes back to draft and its approval is withdrawn. Compute and submit it again once it is right.",
    field: "Why it is reopened",
    submit: "Reopen the run",
    pending: "Reopening…",
  },
};

export interface StepNoteDialogProps {
  step: NoteStep;
  period: string;
  pending: boolean;
  /** Why the step did not go through. */
  failure: SaveAlert | null;
  /** The note, trimmed; null when an optional note was left out. */
  onSubmit: (note: string | null) => void;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/** The note that goes with submitting a run for review or reopening it, checked before it is sent. Loaded when first opened. */
export default function StepNoteDialog({ step, period, pending, failure, onSubmit, onClose, returnFocus }: StepNoteDialogProps) {
  const [note, setNote] = useState("");
  const [checked, setChecked] = useState(false);
  const words = WORDS[step];
  const problem = stepNoteProblem(note, step === "reopen");

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setChecked(true);
    if (problem === null && !pending) {
      onSubmit(note.trim() || null);
    }
  }

  return (
    <FormDialog
      eyebrow="Payroll"
      title={words.title(periodLabel(period))}
      description={words.description}
      submitLabel={words.submit}
      pendingLabel={words.pending}
      pending={pending}
      alert={failure}
      onSubmit={submit}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <TextAreaField
        label={words.field}
        hint={`${note.trim().length} of at most ${STEP_NOTE_MAX} characters. It is kept with the run's history.`}
        rows={3}
        maxLength={STEP_NOTE_MAX}
        value={note}
        onChange={(event) => setNote(event.target.value)}
        error={checked ? (problem ?? undefined) : undefined}
        disabled={pending}
      />
    </FormDialog>
  );
}
