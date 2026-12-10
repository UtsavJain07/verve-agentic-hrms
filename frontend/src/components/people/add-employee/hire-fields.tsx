"use client";

import { useId } from "react";
import { Controller, useWatch, type UseFormReturn } from "react-hook-form";
import { useQuery } from "@tanstack/react-query";

import { useViewer } from "@/components/session/viewer-provider";
import { FormSection } from "@/components/ui/form-section";
import { SelectField } from "@/components/ui/select-field";
import { TextField } from "@/components/ui/text-field";
import { EMPLOYMENT_TYPE_LABELS } from "@/lib/people/labels";
import { departmentsOptions, locationsOptions } from "@/lib/people/queries";
import { ROLE_LABELS } from "@/lib/session/viewer";

import {
  EMPLOYMENT_TYPES,
  GRADE_SUGGESTIONS,
  ROLES,
  type HireFormInput,
  type HireFormValues,
} from "./hire-schema";
import { ManagerPicker } from "./manager-picker";

export type HireForm = UseFormReturn<HireFormInput, unknown, HireFormValues>;

/** The fields of the "Add employee" form, in three groups: the person, the job, and signing in. */
export function HireFields({ form }: { form: HireForm }) {
  const viewer = useViewer();
  const id = useId();
  const departments = useQuery(departmentsOptions());
  const locations = useQuery(locationsOptions());
  const { register, control, setValue } = form;
  const { errors } = form.formState;
  const [departmentId, manager, createUser] = useWatch({ control, name: ["department_id", "manager", "create_user"] });

  // Suggest the department's head as manager, the usual choice, until someone else is picked.
  const department = departments.data?.find((candidate) => candidate.id === departmentId);
  const head = department?.head && department.head.status !== "exited" ? department.head : null;
  // Only admins may create admins; the API refuses it for anyone else.
  const roles = ROLES.filter((role) => role !== "admin" || viewer.role === "admin");

  return (
    <div className="flex flex-col gap-7">
      <FormSection legend="Who they are">
        <TextField label="First name" autoComplete="off" error={errors.first_name?.message} {...register("first_name")} />
        <TextField label="Last name" autoComplete="off" error={errors.last_name?.message} {...register("last_name")} />
        <TextField
          label="Preferred name"
          optional
          autoComplete="off"
          hint="What they like to be called, if not their first name."
          error={errors.preferred_name?.message}
          {...register("preferred_name")}
        />
        <TextField
          label="Work email"
          type="email"
          autoComplete="off"
          spellCheck={false}
          placeholder="name@example.com"
          hint="Also their sign-in email."
          error={errors.work_email?.message}
          {...register("work_email")}
        />
      </FormSection>

      <FormSection legend="Their job">
        <TextField label="Job title" autoComplete="off" error={errors.title?.message} {...register("title")} />
        <TextField
          label="Grade"
          autoComplete="off"
          list={`${id}-grades`}
          placeholder="L3"
          error={errors.grade?.message}
          {...register("grade")}
        />
        <datalist id={`${id}-grades`}>
          {GRADE_SUGGESTIONS.map((grade) => (
            <option key={grade} value={grade} />
          ))}
        </datalist>
        <SelectField
          label="Department"
          disabled={departments.isPending}
          error={errors.department_id?.message ?? (departments.isError ? "Departments did not load. Close this form and try again." : undefined)}
          {...register("department_id")}
        >
          <option value="">{departments.isPending ? "Loading departments…" : "Choose a department"}</option>
          {departments.data?.map((choice) => (
            <option key={choice.id} value={choice.id}>
              {choice.name}
            </option>
          ))}
        </SelectField>
        <SelectField
          label="Office"
          disabled={locations.isPending}
          error={errors.location_id?.message ?? (locations.isError ? "Offices did not load. Close this form and try again." : undefined)}
          {...register("location_id")}
        >
          <option value="">{locations.isPending ? "Loading offices…" : "Choose an office"}</option>
          {locations.data?.map((choice) => (
            <option key={choice.id} value={choice.id}>
              {choice.name} · {choice.city}
            </option>
          ))}
        </SelectField>

        <div className="flex flex-col gap-2 sm:col-span-2">
          <Controller
            control={control}
            name="manager"
            render={({ field, fieldState }) => (
              <ManagerPicker
                id={`${id}-manager`}
                value={field.value}
                onChange={field.onChange}
                inputRef={field.ref}
                hint="They appear under this person in the org chart."
                error={fieldState.error?.message}
              />
            )}
          />
          {manager === null && head && department && (
            <button
              type="button"
              onClick={() => setValue("manager", head, { shouldDirty: true })}
              className="w-fit cursor-pointer text-left text-sm text-terracotta underline-offset-4 hover:underline"
            >
              Choose {head.name}, head of {department.name}
            </button>
          )}
        </div>

        <SelectField label="Employment type" error={errors.employment_type?.message} {...register("employment_type")}>
          {EMPLOYMENT_TYPES.map((type) => (
            <option key={type} value={type}>
              {EMPLOYMENT_TYPE_LABELS[type]}
            </option>
          ))}
        </SelectField>
        <TextField label="First working day" type="date" error={errors.join_date?.message} {...register("join_date")} />
        <TextField
          className="sm:col-span-2"
          label="Skills"
          optional
          autoComplete="off"
          hint="Separate skills with commas, such as Python, SQL, Hiring. Search finds people by them."
          error={errors.skills?.message}
          {...register("skills")}
        />
      </FormSection>

      <FormSection legend="Signing in">
        <label className="flex cursor-pointer items-start gap-3 rounded-tile border border-grout bg-surface-1 p-3 transition-colors duration-hover has-checked:border-terracotta/50 sm:col-span-2">
          <input type="checkbox" className="mt-1 size-4 shrink-0 accent-terracotta" {...register("create_user")} />
          <span className="flex flex-col gap-0.5">
            <span className="text-md text-fg">Give them a Verve sign-in</span>
            <span className="text-sm text-fg-muted">
              Their account uses the work email. They can sign in once a password is set for them.
            </span>
          </span>
        </label>
        {createUser && (
          <SelectField
            label="Role"
            hint="Decides what they can see and do in Verve."
            error={errors.role?.message}
            {...register("role")}
          >
            {roles.map((role) => (
              <option key={role} value={role}>
                {ROLE_LABELS[role]}
              </option>
            ))}
          </SelectField>
        )}
      </FormSection>
    </div>
  );
}
