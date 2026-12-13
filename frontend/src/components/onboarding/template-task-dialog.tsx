"use client";

import { useId, useState, type RefObject } from "react";
import { Controller, useForm, useWatch } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";

import { FormDialog } from "@/components/ui/form-dialog";
import { SegmentedChoice } from "@/components/ui/segmented-choice";
import { SelectField } from "@/components/ui/select-field";
import { TextAreaField } from "@/components/ui/text-area-field";
import { TextField } from "@/components/ui/text-field";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";
import { CHECKLIST_KIND } from "@/lib/onboarding/labels";
import { dueOffsetText } from "@/lib/onboarding/progress";
import {
  DAYS_AFTER_MAX,
  DAYS_BEFORE_MAX,
  TASK_DESCRIPTION_MAX,
  actionTakenBesides,
  canRevokeAccess,
  emptyTemplateTaskForm,
  templateTaskChanges,
  templateTaskFieldFor,
  templateTaskFormFor,
  templateTaskFormSchema,
  type TemplateTaskFormInput,
  type TemplateTaskFormValues,
  type TemplateTaskPatch,
  type Timing,
} from "@/lib/onboarding/template-forms";
import type { OwnerRole, TemplateTaskView, TemplateView } from "@/lib/onboarding/types";

const TIMINGS = [
  { value: "before", label: "Before" },
  { value: "on", label: "On the day" },
  { value: "after", label: "After" },
] as const;

/** The owner roles in words, as the select lists them. */
function ownerChoices(template: TemplateView): { value: OwnerRole; label: string }[] {
  return [
    { value: "hr", label: "HR" },
    { value: "it", label: "IT (any admin)" },
    { value: "manager", label: "Their manager" },
    { value: "employee", label: template.kind === "onboarding" ? "The person joining" : "The person leaving" },
  ];
}

/** The requests saving takes, supplied by the page. */
export interface TemplateTaskRequests {
  add: (template: TemplateView, task: TemplateTaskFormValues) => Promise<unknown>;
  update: (task: TemplateTaskView, patch: TemplateTaskPatch) => Promise<unknown>;
}

export interface TemplateTaskDialogProps {
  template: TemplateView;
  /** The task to edit, or null to add one. */
  task: TemplateTaskView | null;
  requests: TemplateTaskRequests;
  /** Saved: the page refreshes the templates, closes the dialog and says so. */
  onSaved: (title: string, created: boolean) => void;
  onStale?: () => void;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * A task of a checklist template: what it is, whose it is, and when it falls
 * due from the joining or last working day. One IT task of an offboarding
 * template can be the one Verve ticks itself when it turns the leaver's
 * sign-in off. Loaded when first opened.
 */
export default function TemplateTaskDialog({ template, task, requests, onSaved, onStale, onClose, returnFocus }: TemplateTaskDialogProps) {
  const [actionTaken] = useState(() => actionTakenBesides(template, task?.id ?? null));
  const [schema] = useState(() => templateTaskFormSchema(template.kind, actionTaken));
  const [defaults] = useState<TemplateTaskFormInput>(() => (task ? templateTaskFormFor(task) : emptyTemplateTaskForm(template.kind)));
  const form = useForm<TemplateTaskFormInput, unknown, TemplateTaskFormValues>({ resolver: zodResolver(schema), defaultValues: defaults });
  const { errors } = form.formState;
  const [owner, timing, days] = useWatch({ control: form.control, name: ["owner_role", "timing", "days"] });
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [saving, setSaving] = useState(false);
  const revokeId = useId();
  const anchor = CHECKLIST_KIND[template.kind].anchor;
  const showRevoke = template.kind === "offboarding" && owner === "it";

  async function save(values: TemplateTaskFormValues) {
    setAlert(null);
    if (task && Object.keys(templateTaskChanges(task, values)).length === 0) {
      onClose();
      return;
    }
    setSaving(true);
    try {
      if (task) {
        await requests.update(task, templateTaskChanges(task, values));
      } else {
        await requests.add(template, values);
      }
      onSaved(values.title, task === null);
    } catch (error) {
      setAlert(
        explainSaveFailure(error, {
          fieldFor: templateTaskFieldFor,
          showOnField: (field, message, first) => form.setError(field, { type: "server", message }, { shouldFocus: first }),
        }),
      );
      if (isStale(error)) {
        onStale?.();
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <FormDialog
      eyebrow={template.name}
      title={task ? "Edit task" : "New task"}
      description={`Every checklist made from this template from now on gets the task, due on a day counted from ${anchor}.`}
      submitLabel={task ? "Save changes" : "Add task"}
      pendingLabel="Saving…"
      pending={saving}
      alert={alert}
      onSubmit={(event) => void form.handleSubmit(save)(event)}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField label="Title" autoComplete="off" className="sm:col-span-2" error={errors.title?.message} {...form.register("title")} />
        <TextAreaField
          label="Description (optional)"
          rows={3}
          className="sm:col-span-2"
          hint={`What to do, and where. Up to ${TASK_DESCRIPTION_MAX.toLocaleString("en-IN")} characters.`}
          error={errors.description?.message}
          {...form.register("description")}
        />
        <SelectField label="Whose task" className="sm:col-span-2" error={errors.owner_role?.message} {...form.register("owner_role")}>
          {ownerChoices(template).map((choice) => (
            <option key={choice.value} value={choice.value}>
              {choice.label}
            </option>
          ))}
        </SelectField>
        <Controller
          control={form.control}
          name="timing"
          render={({ field }) => <SegmentedChoice<Timing> legend="When it is due" choices={TIMINGS} value={field.value} onChange={field.onChange} />}
        />
        {timing !== "on" && (
          <TextField
            label="Days"
            inputMode="numeric"
            autoComplete="off"
            hint={`From 1 to ${timing === "before" ? DAYS_BEFORE_MAX : DAYS_AFTER_MAX}.`}
            error={errors.days?.message}
            {...form.register("days")}
          />
        )}
        <p className="text-sm text-fg-muted sm:col-span-2" aria-live="polite" data-testid="due-offset">
          {dueText(timing, days, template)}
        </p>
        {showRevoke && (
          <label className="flex cursor-pointer items-start gap-3 rounded-tile border border-grout bg-surface-1 p-3 has-checked:border-terracotta/50 has-disabled:cursor-default has-disabled:opacity-60 sm:col-span-2">
            <input
              type="checkbox"
              aria-labelledby={`${revokeId}-label`}
              aria-describedby={`${revokeId}-hint`}
              className="mt-1 size-4 shrink-0 accent-terracotta"
              disabled={!canRevokeAccess(template.kind, owner, actionTaken)}
              {...form.register("revoke_access")}
            />
            <span className="flex flex-col gap-0.5">
              <span id={`${revokeId}-label`} className="text-md text-fg">
                Verve ticks this when it turns the sign-in off
              </span>
              <span id={`${revokeId}-hint`} className="text-sm text-fg-muted">
                {actionTaken
                  ? "Another task of this template does this already: a template has one at most."
                  : "The night after the last working day. Nobody ticks this task by hand."}
              </span>
            </span>
          </label>
        )}
      </div>
    </FormDialog>
  );
}

/** The due day in words as the form stands, or a prompt while the days are not a number yet. */
function dueText(timing: Timing, days: string, template: TemplateView): string {
  if (timing === "on") {
    return `Due ${dueOffsetText(0, template.kind).toLowerCase()}.`;
  }
  const count = Number(days.trim());
  if (!/^\d{1,3}$/.test(days.trim()) || count < 1) {
    return `Enter how many days ${timing} ${CHECKLIST_KIND[template.kind].anchor}.`;
  }
  return `Due ${dueOffsetText(timing === "before" ? -count : count, template.kind)}.`;
}
