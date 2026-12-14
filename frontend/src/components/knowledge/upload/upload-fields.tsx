"use client";

import { useId } from "react";

import { PersonSearchField } from "@/components/recruiting/jobs/person-search-field";
import { FieldMessages, describedBy } from "@/components/ui/field-message";
import { SelectField } from "@/components/ui/select-field";
import { TextAreaField } from "@/components/ui/text-area-field";
import { TextField } from "@/components/ui/text-field";
import { AUDIENCE_ROLES, ROLE_CHOICE_LABELS, audienceSentence } from "@/lib/knowledge/audience";
import { CATEGORIES, CATEGORY_LABELS } from "@/lib/knowledge/labels";
import type { AudienceRole, DocumentCategory, NamedRef } from "@/lib/knowledge/types";
import { DOCUMENT_ACCEPT, type DocumentField, type DocumentFormInput, type VersionField, type VersionFormInput } from "@/lib/knowledge/upload-form";

/*
 * The upload drawer's fields: a new policy's (its file, title, category,
 * audience, date, note and owner) and a new version's (its file, date, note
 * and, if it changes, its title). Each field sits in a `data-field` box, so
 * the drawer can put focus on the first one with a problem.
 */

function sizeText(bytes: number): string {
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

interface PolicyFileInputProps {
  file: File | null;
  onChange: (file: File | null) => void;
  error?: string;
}

/** The policy's file. Its size and type are checked here only as a hint: the API reads the file itself. */
export function PolicyFileInput({ file, onChange, error }: PolicyFileInputProps) {
  const id = useId();
  const hint = file ? `${file.name}, ${sizeText(file.size)}.` : "A PDF, Word (.docx), Markdown (.md) or text (.txt) file, up to 5 MB.";
  return (
    <div data-field="file" className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-sm text-fg-muted">
        File
      </label>
      <input
        id={id}
        type="file"
        accept={DOCUMENT_ACCEPT}
        onChange={(event) => onChange(event.target.files?.[0] ?? null)}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy(id, hint, error)}
        data-testid="policy-file"
        className="w-full cursor-pointer rounded-tile border border-grout-strong bg-surface-1 px-3 py-2 text-md text-fg file:mr-3 file:cursor-pointer file:rounded-[6px] file:border-0 file:bg-surface-2 file:px-3 file:py-1 file:text-fg aria-invalid:border-vermilion"
      />
      <FieldMessages id={id} hint={hint} error={error} />
    </div>
  );
}

interface CheckGroupProps<T extends string> {
  legend: string;
  options: readonly { value: T; label: string }[];
  chosen: readonly T[];
  onChange: (chosen: T[]) => void;
  testId: string;
}

/** A row of checkboxes under one legend; the order of the choices is the options' order. */
function CheckGroup<T extends string>({ legend, options, chosen, onChange, testId }: CheckGroupProps<T>) {
  if (options.length === 0) {
    return null;
  }
  function toggle(value: T, checked: boolean) {
    const next = checked ? [...chosen, value] : chosen.filter((item) => item !== value);
    onChange(options.map((option) => option.value).filter((item) => next.includes(item)));
  }
  return (
    <fieldset className="flex flex-col gap-2" data-testid={testId}>
      <legend className="mb-2 text-sm text-fg">{legend}</legend>
      <div className="grid gap-x-4 gap-y-2 sm:grid-cols-2">
        {options.map((option) => (
          <label key={option.value} className="flex cursor-pointer items-center gap-2.5 text-md text-fg">
            <input
              type="checkbox"
              checked={chosen.includes(option.value)}
              onChange={(event) => toggle(option.value, event.target.checked)}
              className="size-4 cursor-pointer accent-terracotta"
            />
            {option.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

interface AudienceFieldsProps {
  roles: readonly AudienceRole[];
  departmentIds: readonly string[];
  locationIds: readonly string[];
  departments: readonly NamedRef[];
  locations: readonly NamedRef[];
  onChange: (audience: { roles: AudienceRole[]; department_ids: string[]; location_ids: string[] }) => void;
  error?: string;
}

/** Who may read the policy: roles, departments and offices, each narrowing the others; nothing ticked means everyone. */
export function AudienceFields({ roles, departmentIds, locationIds, departments, locations, onChange, error }: AudienceFieldsProps) {
  const id = useId();
  const current = { roles: [...roles], department_ids: [...departmentIds], location_ids: [...locationIds] };
  const sentence = audienceSentence({
    roles: [...roles],
    departments: departments.filter((department) => departmentIds.includes(department.id)),
    locations: locations.filter((location) => locationIds.includes(location.id)),
  });
  const byName = (a: NamedRef, b: NamedRef) => a.name.localeCompare(b.name);
  return (
    <fieldset data-field="roles" className="flex flex-col gap-4 rounded-tile border border-grout p-4" aria-describedby={describedBy(id, sentence, error)}>
      <legend className="px-1 text-sm text-fg-muted">Who may read it</legend>
      <CheckGroup
        legend="Roles"
        options={AUDIENCE_ROLES.map((role) => ({ value: role, label: ROLE_CHOICE_LABELS[role] }))}
        chosen={roles}
        onChange={(chosen) => onChange({ ...current, roles: chosen })}
        testId="audience-roles"
      />
      <CheckGroup
        legend="Departments"
        options={[...departments].sort(byName).map((department) => ({ value: department.id, label: department.name }))}
        chosen={departmentIds}
        onChange={(chosen) => onChange({ ...current, department_ids: chosen })}
        testId="audience-departments"
      />
      <CheckGroup
        legend="Offices"
        options={[...locations].sort(byName).map((location) => ({ value: location.id, label: location.name }))}
        chosen={locationIds}
        onChange={(chosen) => onChange({ ...current, location_ids: chosen })}
        testId="audience-locations"
      />
      <FieldMessages id={id} hint={<>Leave everything unticked for everyone. Now: {sentence}.</>} error={error} />
    </fieldset>
  );
}

type Errors<F extends string> = Partial<Record<F, string>>;

interface DocumentFieldsProps {
  values: DocumentFormInput;
  errors: Errors<DocumentField>;
  file: File | null;
  onFile: (file: File | null) => void;
  onChange: <K extends keyof DocumentFormInput>(field: K, value: DocumentFormInput[K]) => void;
  departments: readonly NamedRef[];
  locations: readonly NamedRef[];
}

/** A new policy's fields, the file first: choosing it fills in a title, which can then be changed. */
export function DocumentFields({ values, errors, file, onFile, onChange, departments, locations }: DocumentFieldsProps) {
  return (
    <div className="flex flex-col gap-5">
      <PolicyFileInput file={file} onChange={onFile} error={errors.file} />
      <div data-field="title">
        <TextField label="Title" autoComplete="off" value={values.title} onChange={(event) => onChange("title", event.target.value)} error={errors.title} />
      </div>
      <div className="grid gap-5 sm:grid-cols-2">
        <div data-field="category">
          <SelectField label="Category" value={values.category} onChange={(event) => onChange("category", event.target.value as DocumentCategory)} error={errors.category}>
            {CATEGORIES.map((category) => (
              <option key={category} value={category}>
                {CATEGORY_LABELS[category]}
              </option>
            ))}
          </SelectField>
        </div>
        <div data-field="effective_from">
          <TextField
            label="In force from"
            type="date"
            value={values.effective_from}
            onChange={(event) => onChange("effective_from", event.target.value)}
            error={errors.effective_from}
          />
        </div>
      </div>
      <AudienceFields
        roles={values.roles}
        departmentIds={values.department_ids}
        locationIds={values.location_ids}
        departments={departments}
        locations={locations}
        onChange={(audience) => {
          onChange("roles", audience.roles);
          onChange("department_ids", audience.department_ids);
          onChange("location_ids", audience.location_ids);
        }}
        error={errors.roles ?? errors.department_ids ?? errors.location_ids}
      />
      <div data-field="owner">
        <PersonSearchField
          label="Owner (optional)"
          value={values.owner ?? null}
          onChange={(person) => onChange("owner", person)}
          hint="The person who answers questions about the policy."
          error={errors.owner}
        />
      </div>
      <div data-field="change_note">
        <TextAreaField label="Note (optional)" rows={3} value={values.change_note} onChange={(event) => onChange("change_note", event.target.value)} error={errors.change_note} />
      </div>
    </div>
  );
}

interface VersionFieldsProps {
  values: VersionFormInput;
  errors: Errors<VersionField>;
  file: File | null;
  onFile: (file: File | null) => void;
  onChange: <K extends keyof VersionFormInput>(field: K, value: VersionFormInput[K]) => void;
  /** The API's today: a new version takes effect on it or later. */
  today: string;
  /** The title the policy has now, shown as the placeholder of the new title. */
  currentTitle: string;
}

/** A new version's fields: its file, when it takes effect, what changed and, only if it changes, its title. */
export function VersionFields({ values, errors, file, onFile, onChange, today, currentTitle }: VersionFieldsProps) {
  return (
    <div className="flex flex-col gap-5">
      <PolicyFileInput file={file} onChange={onFile} error={errors.file} />
      <div data-field="effective_from">
        <TextField
          label="In force from"
          type="date"
          min={today}
          value={values.effective_from}
          onChange={(event) => onChange("effective_from", event.target.value)}
          hint="A later date schedules it: it is readable at once and answers questions from that day."
          error={errors.effective_from}
        />
      </div>
      <div data-field="change_note">
        <TextAreaField label="What changed (optional)" rows={3} value={values.change_note} onChange={(event) => onChange("change_note", event.target.value)} error={errors.change_note} />
      </div>
      <div data-field="title">
        <TextField
          label="New title"
          optional
          autoComplete="off"
          placeholder={currentTitle}
          value={values.title}
          onChange={(event) => onChange("title", event.target.value)}
          error={errors.title}
        />
      </div>
    </div>
  );
}
