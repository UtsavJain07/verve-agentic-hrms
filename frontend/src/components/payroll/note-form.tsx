"use client";

import { useState, type FormEvent } from "react";
import { Check, LoaderCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { TextAreaField } from "@/components/ui/text-area-field";
import { NOTE_MAX, NOTE_MIN, noteProblem } from "@/lib/payroll/anomalies";

interface NoteFormProps {
  /** Names the note box, such as "Why this is fine for Priya". */
  label: string;
  submitLabel: string;
  pending: boolean;
  onSubmit: (note: string) => void;
  onCancel: () => void;
}

/** Accepting takes a note that says why the anomaly is fine; it is checked here before anything is sent. */
export function NoteForm({ label, submitLabel, pending, onSubmit, onCancel }: NoteFormProps) {
  const [note, setNote] = useState("");
  const [checked, setChecked] = useState(false);
  const problem = noteProblem(note);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setChecked(true);
    if (problem === null) {
      onSubmit(note.trim());
    }
  }

  return (
    <form noValidate onSubmit={submit} className="flex flex-col gap-3 rounded-tile border border-grout bg-surface-2/60 p-3">
      <TextAreaField
        label={label}
        hint={`${note.trim().length} of at least ${NOTE_MIN} characters. HR and the finalizer read it.`}
        rows={2}
        maxLength={NOTE_MAX}
        value={note}
        onChange={(event) => setNote(event.target.value)}
        error={checked && problem ? problem : undefined}
        // The form opens because someone asked to write a note, so the box takes focus.
        autoFocus
      />
      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="ghost" size="sm" onClick={onCancel} disabled={pending}>
          Cancel
        </Button>
        <Button type="submit" size="sm" disabled={pending}>
          {pending ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Check aria-hidden />}
          {submitLabel}
        </Button>
      </div>
    </form>
  );
}
