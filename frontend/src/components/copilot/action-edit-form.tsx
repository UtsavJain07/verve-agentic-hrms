"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, LoaderCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select-field";
import { TextAreaField } from "@/components/ui/text-area-field";
import { TextField } from "@/components/ui/text-field";
import {
  DECISION_CHOICES,
  FREE_TEXT_MAX,
  HALF_CHOICES,
  WORK_MODE_CHOICES,
  editFields,
  editedArgs,
  initialValues,
  validateEdit,
  type EditField,
} from "@/lib/copilot/edit-form";
import { leaveTypesOptions } from "@/lib/leave/queries";

interface ActionEditFormProps {
  /** The arguments the action may change. */
  editable: readonly string[];
  /** Its arguments now, to start from; null when they are not known. */
  args: Readonly<Record<string, unknown>> | null;
  /** The API's messages about the last edit sent, by argument. */
  serverErrors: Readonly<Record<string, string>>;
  pending: boolean;
  /** Sends the edited arguments; the change is approved with them. */
  onSave: (args: Record<string, unknown>) => void;
  onCancel: () => void;
}

/** The leave types a person can pick, as their codes; the action's own type stays a choice even if it is no longer offered. */
function LeaveTypeChoices({ current }: { current: string }) {
  const types = useQuery(leaveTypesOptions());
  const offered = (types.data ?? []).filter((type) => type.active);
  const codes = new Set(offered.map((type) => type.code));
  return (
    <>
      {current !== "" && !codes.has(current) && <option value={current}>{current}</option>}
      {offered.map((type) => (
        <option key={type.code} value={type.code}>
          {type.name} ({type.code})
        </option>
      ))}
    </>
  );
}

function FieldControl({ field, value, error, onChange, disabled }: { field: EditField; value: string; error?: string; onChange: (value: string) => void; disabled: boolean }) {
  const common = { label: field.label, error, disabled, name: field.name };
  switch (field.kind) {
    case "leave-type":
      return (
        <SelectField {...common} value={value} onChange={(event) => onChange(event.target.value)}>
          <LeaveTypeChoices current={value} />
        </SelectField>
      );
    case "half": {
      const choices = HALF_CHOICES[field.name === "end_half" ? "end_half" : "start_half"];
      return (
        <SelectField {...common} value={value || choices[0]!.value} onChange={(event) => onChange(event.target.value)}>
          {choices.map((choice) => (
            <option key={choice.value} value={choice.value}>
              {choice.label}
            </option>
          ))}
        </SelectField>
      );
    }
    case "work-mode":
    case "decision": {
      const choices = field.kind === "work-mode" ? WORK_MODE_CHOICES : DECISION_CHOICES;
      return (
        <SelectField {...common} value={value || choices[0].value} onChange={(event) => onChange(event.target.value)}>
          {choices.map((choice) => (
            <option key={choice.value} value={choice.value}>
              {choice.label}
            </option>
          ))}
        </SelectField>
      );
    }
    case "date":
      return <TextField {...common} type="date" value={value} onChange={(event) => onChange(event.target.value)} />;
    case "time":
      return <TextField {...common} type="time" value={value} onChange={(event) => onChange(event.target.value)} />;
    case "text":
      return (
        <TextAreaField
          {...common}
          label={field.optional ? `${field.label} (optional)` : field.label}
          rows={2}
          maxLength={FREE_TEXT_MAX}
          value={value}
          onChange={(event) => onChange(event.target.value)}
        />
      );
    case "line":
      return <TextField {...common} optional={field.optional} value={value} onChange={(event) => onChange(event.target.value)} />;
  }
}

/**
 * The fields of a proposed change that the asker may edit before approving
 * it: dates, halves, the leave type and the reason; check-in and check-out
 * times; a decision and its note. The browser checks the same limits as the
 * API; the API's own objections show on their fields. Saving approves the
 * change as edited.
 */
export function ActionEditForm({ editable, args, serverErrors, pending, onSave, onCancel }: ActionEditFormProps) {
  const fields = editFields(editable);
  const [values, setValues] = useState(() => initialValues(fields, args));
  const [problems, setProblems] = useState<Record<string, string>>(serverErrors);
  const [shownServerErrors, setShownServerErrors] = useState(serverErrors);
  const form = useRef<HTMLFormElement | null>(null);

  // The API's objections replace the browser's (adjusted while rendering, as React suggests for state that follows props)…
  if (serverErrors !== shownServerErrors) {
    setShownServerErrors(serverErrors);
    if (Object.keys(serverErrors).length > 0) {
      setProblems(serverErrors);
    }
  }

  // …and focus goes to the first field they name.
  useEffect(() => {
    const first = Object.keys(serverErrors)[0];
    if (first !== undefined) {
      form.current?.querySelector<HTMLElement>(`[name="${CSS.escape(first)}"]`)?.focus();
    }
  }, [serverErrors]);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const found = validateEdit(fields, values);
    setProblems(found);
    const first = fields.find((field) => found[field.name]);
    if (first) {
      form.current?.querySelector<HTMLElement>(`[name="${CSS.escape(first.name)}"]`)?.focus();
      return;
    }
    onSave(editedArgs(args, fields, values));
  }

  return (
    <form ref={form} noValidate onSubmit={handleSubmit} aria-label="Edit before approving" data-testid="action-edit-form" className="flex flex-col gap-4 rounded-tile border border-grout bg-surface-1 p-4">
      <div className="grid gap-4 sm:grid-cols-2">
        {fields.map((field) => (
          <div key={field.name} className={field.kind === "text" ? "sm:col-span-2" : undefined}>
            <FieldControl
              field={field}
              value={values[field.name] ?? ""}
              error={problems[field.name]}
              disabled={pending}
              onChange={(value) => setValues((current) => ({ ...current, [field.name]: value }))}
            />
          </div>
        ))}
      </div>
      <div className="flex flex-wrap justify-end gap-3">
        <Button type="button" variant="ghost" onClick={onCancel} disabled={pending}>
          Cancel
        </Button>
        <Button type="submit" disabled={pending}>
          {pending ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Check aria-hidden />}
          Save and approve
        </Button>
      </div>
    </form>
  );
}
