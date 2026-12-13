"use client";

import { useId, useState, type RefObject } from "react";
import { Controller, useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { UserMinus, UserPlus } from "lucide-react";

import { FormDialog } from "@/components/ui/form-dialog";
import { SegmentedChoice } from "@/components/ui/segmented-choice";
import { SelectField } from "@/components/ui/select-field";
import { TextField } from "@/components/ui/text-field";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";
import { templateScope } from "@/lib/onboarding/labels";
import {
  TEMPLATE_EXISTS,
  emptyTemplateForm,
  templateChanges,
  templateCreateBody,
  templateFieldFor,
  templateFormFor,
  templateFormSchema,
  type TemplateCreateBody,
  type TemplateFormInput,
  type TemplateFormValues,
  type TemplatePatch,
} from "@/lib/onboarding/template-forms";
import type { ChecklistKind, NamedRef, TemplateView } from "@/lib/onboarding/types";
import { EMPLOYMENT_TYPE_LABELS } from "@/lib/people/labels";

const KINDS = [
  { value: "onboarding", label: "Joining", icon: UserPlus },
  { value: "offboarding", label: "Leaving", icon: UserMinus },
] as const;

const EMPLOYMENT_TYPES = Object.entries(EMPLOYMENT_TYPE_LABELS) as [keyof typeof EMPLOYMENT_TYPE_LABELS, string][];

/** The requests saving takes, supplied by the page. */
export interface TemplateRequests {
  create: (body: TemplateCreateBody) => Promise<unknown>;
  update: (template: TemplateView, patch: TemplatePatch) => Promise<unknown>;
}

export interface TemplateDialogProps {
  /** The template to rename or switch off, or null to make one. */
  template: TemplateView | null;
  /** The kind a new template starts as. */
  kind?: ChecklistKind;
  /** The departments a template can be for. */
  departments: readonly NamedRef[];
  requests: TemplateRequests;
  /** Saved: the page refreshes the templates, closes the dialog and says so. */
  onSaved: (name: string, created: boolean) => void;
  onStale?: () => void;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * HR makes a checklist template for joiners or leavers, for one department
 * and employment type or for all of them; once made, it can be renamed or
 * switched off. Loaded when first opened.
 */
export default function TemplateDialog({ template, kind = "onboarding", departments, requests, onSaved, onStale, onClose, returnFocus }: TemplateDialogProps) {
  const [defaults] = useState<TemplateFormInput>(() => (template ? templateFormFor(template) : emptyTemplateForm(kind)));
  const form = useForm<TemplateFormInput, unknown, TemplateFormValues>({ resolver: zodResolver(templateFormSchema), defaultValues: defaults });
  const { errors } = form.formState;
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [saving, setSaving] = useState(false);
  const activeId = useId();

  async function save(values: TemplateFormValues) {
    setAlert(null);
    if (template && Object.keys(templateChanges(template, values)).length === 0) {
      onClose();
      return;
    }
    setSaving(true);
    try {
      if (template) {
        await requests.update(template, templateChanges(template, values));
      } else {
        await requests.create(templateCreateBody(values));
      }
      onSaved(values.name, template === null);
    } catch (error) {
      setAlert(
        explainSaveFailure(error, {
          fieldFor: templateFieldFor,
          showOnField: (field, message, first) => form.setError(field, { type: "server", message }, { shouldFocus: first }),
          // Only making a template can clash: its kind, department and employment type are taken.
          conflict: template ? undefined : TEMPLATE_EXISTS,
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
      eyebrow="Checklist templates"
      title={template ? `Edit ${template.name}` : "New template"}
      description={
        template
          ? "Rename it, or switch it off so new checklists leave its tasks out. Checklists already made keep theirs."
          : "Everyone it matches gets its tasks: a checklist gathers the tasks of every switched-on template that fits the person."
      }
      submitLabel={template ? "Save changes" : "Create template"}
      pendingLabel="Saving…"
      pending={saving}
      alert={alert}
      onSubmit={(event) => void form.handleSubmit(save)(event)}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        {template ? (
          <p className="text-md text-fg sm:col-span-2" data-testid="template-scope">
            {templateScope(template)}
          </p>
        ) : (
          <>
            <Controller
              control={form.control}
              name="kind"
              render={({ field }) => (
                <SegmentedChoice<ChecklistKind> legend="For people" className="sm:col-span-2" choices={KINDS} value={field.value} onChange={field.onChange} />
              )}
            />
            <SelectField label="Department" error={errors.department_id?.message} {...form.register("department_id")}>
              <option value="">Every department</option>
              {departments.map((department) => (
                <option key={department.id} value={department.id}>
                  {department.name}
                </option>
              ))}
            </SelectField>
            <SelectField label="Employment type" error={errors.employment_type?.message} {...form.register("employment_type")}>
              <option value="">Every employment type</option>
              {EMPLOYMENT_TYPES.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </SelectField>
          </>
        )}
        <TextField label="Name" autoComplete="off" className="sm:col-span-2" error={errors.name?.message} {...form.register("name")} />
        {template && (
          <label className="flex cursor-pointer items-start gap-3 rounded-tile border border-grout bg-surface-1 p-3 has-checked:border-terracotta/50 sm:col-span-2">
            <input
              type="checkbox"
              aria-labelledby={`${activeId}-label`}
              aria-describedby={`${activeId}-hint`}
              className="mt-1 size-4 shrink-0 accent-terracotta"
              {...form.register("active")}
            />
            <span className="flex flex-col gap-0.5">
              <span id={`${activeId}-label`} className="text-md text-fg">
                Use for new checklists
              </span>
              <span id={`${activeId}-hint`} className="text-sm text-fg-muted">
                Switched off, it stays here and can be switched on again.
              </span>
            </span>
          </label>
        )}
      </div>
    </FormDialog>
  );
}
