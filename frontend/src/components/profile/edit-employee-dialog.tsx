"use client";

import { useState, type RefObject } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { toast } from "sonner";

import { LadderGradeField } from "@/components/people/grade-field";
import { QueryProvider } from "@/components/providers/query-provider";
import { FormDialog } from "@/components/ui/form-dialog";
import { TextField } from "@/components/ui/text-field";
import { api } from "@/lib/api/client";
import { ifMatch, unwrap } from "@/lib/api/request";
import type { Employee } from "@/lib/api/types";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";

import { changedFields, editEmployeeSchema, editFieldFor, formForEmployee, type EditInput, type EditValues } from "./edit-employee-schema";

interface EditEmployeeDialogProps {
  employee: Employee;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * HR corrects a person's record. Only changed fields are sent, with the
 * version the form was filled from, so a save never overwrites someone
 * else's newer change.
 */
export default function EditEmployeeDialog({ employee, onClose, returnFocus }: EditEmployeeDialogProps) {
  const router = useRouter();
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [saving, setSaving] = useState(false);
  const form = useForm<EditInput, unknown, EditValues>({ resolver: zodResolver(editEmployeeSchema), defaultValues: formForEmployee(employee) });
  const { errors } = form.formState;

  async function save(values: EditValues) {
    const change = changedFields(employee, values);
    if (Object.keys(change).length === 0) {
      onClose();
      return;
    }
    setAlert(null);
    setSaving(true);
    try {
      await unwrap(
        api.PATCH("/people/{employee_id}", {
          // The version this form was filled from: if someone saved since, the API refuses (412).
          params: { path: { employee_id: employee.id }, header: { "If-Match": ifMatch(employee.version) } },
          body: change,
        }),
      );
      toast.success(`Saved ${employee.name}'s details`);
      onClose();
      router.refresh();
    } catch (error) {
      setAlert(
        explainSaveFailure(error, {
          fieldFor: editFieldFor,
          showOnField: (field, message, first) => form.setError(field, { type: "server", message }, { shouldFocus: first }),
          conflict: { field: "work_email", message: "Someone else already signs in with this email." },
        }),
      );
      if (isStale(error)) {
        // Fresh data (and a fresh version) arrive as new props; what was typed stays in the form.
        router.refresh();
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <FormDialog
      eyebrow="Correct a record"
      title={`Edit ${employee.name}`}
      description="Changes are saved to the audit log. A new work email also becomes their sign-in email."
      submitLabel="Save changes"
      pendingLabel="Saving…"
      pending={saving}
      alert={alert}
      onSubmit={form.handleSubmit(save)}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField label="Job title" autoComplete="off" error={errors.title?.message} {...form.register("title")} />
        <QueryProvider>
          <LadderGradeField current={employee.grade} error={errors.grade?.message} registration={form.register("grade")} />
        </QueryProvider>
        <TextField
          label="Preferred name"
          optional
          autoComplete="off"
          hint="Leave empty if they go by their first name."
          error={errors.preferred_name?.message}
          {...form.register("preferred_name")}
        />
        <TextField
          label="Work email"
          type="email"
          autoComplete="off"
          spellCheck={false}
          error={errors.work_email?.message}
          {...form.register("work_email")}
        />
        <TextField
          className="sm:col-span-2"
          label="Skills"
          optional
          autoComplete="off"
          hint="Separate skills with commas."
          error={errors.skills?.message}
          {...form.register("skills")}
        />
      </div>
    </FormDialog>
  );
}
