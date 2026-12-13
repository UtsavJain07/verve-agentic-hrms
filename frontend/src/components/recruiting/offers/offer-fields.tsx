"use client";

import { useId } from "react";
import { X } from "lucide-react";

import { PersonSearch } from "@/components/recruiting/interviews/person-search";
import { FieldMessages } from "@/components/ui/field-message";
import { FormSection } from "@/components/ui/form-section";
import { SelectField } from "@/components/ui/select-field";
import { TextField } from "@/components/ui/text-field";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { EmploymentType } from "@/lib/api/types";
import { EMPLOYMENT_TYPE_LABELS } from "@/lib/people/labels";
import type { GradeOption } from "@/lib/performance/grades";
import type { PersonView } from "@/lib/performance/types";
import { GRADE_MAX, TITLE_MAX, type OfferField, type OfferForm, type OfferTemplateView } from "@/lib/recruiting/offers";

import { RupeeField } from "./rupee-field";

interface Option {
  id: string;
  name: string;
}

export interface OfferFieldsProps {
  form: OfferForm;
  onChange: (patch: Partial<OfferForm>) => void;
  /** The problems to show, field by field. */
  errors: Partial<Record<OfferField, string>>;
  templates: readonly OfferTemplateView[];
  departments: readonly Option[];
  offices: readonly Option[];
  /** The ladder's grades within the job's range, lowest first; empty while grades are typed. */
  grades: readonly GradeOption[];
  /** The company's date: neither date may be before it. */
  today: string;
}

const EMPLOYMENT_TYPES = Object.keys(EMPLOYMENT_TYPE_LABELS) as EmploymentType[];

/**
 * The terms of an offer: the letter's template, the role (filled in from
 * the job), who the person reports to, the CTC in rupees, and the start and
 * expiry dates. The parent owns the values and decides when they are saved.
 * Each field carries its key as `data-field`, so the parent can move focus to
 * the first one with a problem.
 */
export function OfferFields({ form, onChange, errors, templates, departments, offices, grades, today }: OfferFieldsProps) {
  return (
    <div className="flex flex-col gap-7" data-testid="offer-fields">
      <SelectField
        data-field="templateId"
        label="Letter template"
        value={form.templateId}
        onChange={(event) => onChange({ templateId: event.target.value })}
        hint="The letter is written from it when the draft is saved."
        error={errors.templateId}
      >
        <option value="">Choose a template</option>
        {templates.map((template) => (
          <option key={template.id} value={template.id}>
            {template.name}
          </option>
        ))}
      </SelectField>

      <FormSection legend="The role">
        <TextField
          data-field="title"
          label="Job title"
          maxLength={TITLE_MAX}
          value={form.title}
          onChange={(event) => onChange({ title: event.target.value })}
          error={errors.title}
        />
        <GradeField grades={grades} value={form.grade} onChange={(grade) => onChange({ grade })} error={errors.grade} />
        <OptionSelect
          field="departmentId"
          label="Department"
          options={departments}
          value={form.departmentId}
          onChange={(departmentId) => onChange({ departmentId })}
          error={errors.departmentId}
        />
        <OptionSelect
          field="locationId"
          label="Office"
          options={offices}
          value={form.locationId}
          onChange={(locationId) => onChange({ locationId })}
          error={errors.locationId}
        />
        <SelectField
          data-field="employmentType"
          label="Employment"
          value={form.employmentType}
          onChange={(event) => onChange({ employmentType: event.target.value as EmploymentType })}
          error={errors.employmentType}
        >
          {EMPLOYMENT_TYPES.map((type) => (
            <option key={type} value={type}>
              {EMPLOYMENT_TYPE_LABELS[type]}
            </option>
          ))}
        </SelectField>
        <ManagerField manager={form.manager} onChange={(manager) => onChange({ manager })} error={errors.manager} />
      </FormSection>

      <FormSection legend="Pay and dates">
        <RupeeField
          field="annualCtc"
          label="Annual CTC"
          value={form.annualCtc}
          onChange={(annualCtc) => onChange({ annualCtc })}
          error={errors.annualCtc}
        />
        <TextField
          data-field="startDate"
          type="date"
          label="Start date"
          min={today}
          value={form.startDate}
          onChange={(event) => onChange({ startDate: event.target.value })}
          error={errors.startDate}
        />
        <TextField
          data-field="expiresOn"
          type="date"
          label="Answer by"
          min={today}
          max={form.startDate || undefined}
          value={form.expiresOn}
          onChange={(event) => onChange({ expiresOn: event.target.value })}
          hint="The offer expires after this day, which is on or before the start date."
          error={errors.expiresOn}
        />
      </FormSection>
    </div>
  );
}

interface OptionSelectProps {
  field: OfferField;
  label: string;
  options: readonly Option[];
  value: string;
  onChange: (id: string) => void;
  error?: string;
}

function OptionSelect({ field, label, options, value, onChange, error }: OptionSelectProps) {
  return (
    <SelectField data-field={field} label={label} value={value} onChange={(event) => onChange(event.target.value)} error={error}>
      <option value="">Choose</option>
      {options.map((option) => (
        <option key={option.id} value={option.id}>
          {option.name}
        </option>
      ))}
    </SelectField>
  );
}

interface GradeFieldProps {
  grades: readonly GradeOption[];
  value: string;
  onChange: (grade: string) => void;
  error?: string;
}

/** The grade: a choice within the job's range while the ladder has grades, else typed. */
function GradeField({ grades, value, onChange, error }: GradeFieldProps) {
  if (grades.length === 0) {
    return (
      <TextField
        data-field="grade"
        label="Grade"
        maxLength={GRADE_MAX}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        hint="Such as L3."
        error={error}
      />
    );
  }
  return (
    <SelectField
      data-field="grade"
      label="Grade"
      value={value}
      onChange={(event) => onChange(event.target.value)}
      hint="Within the job's range."
      error={error}
    >
      <option value="">Choose</option>
      {grades.map((grade) => (
        <option key={grade.code} value={grade.code}>
          {grade.name && grade.name !== grade.code ? `${grade.code} · ${grade.name}` : grade.code}
        </option>
      ))}
    </SelectField>
  );
}

interface ManagerFieldProps {
  manager: PersonView | null;
  onChange: (manager: PersonView | null) => void;
  error?: string;
}

/** Who the new person reports to: the hiring manager unless changed, or nobody yet. */
function ManagerField({ manager, onChange, error }: ManagerFieldProps) {
  const id = useId();
  if (manager === null) {
    return (
      <div className="min-w-0" data-field="manager">
        <PersonSearch label="Reports to (optional)" exclude={[]} onPick={onChange} error={error} />
      </div>
    );
  }
  return (
    <div className="flex min-w-0 flex-col gap-1.5" data-field="manager">
      <span className="text-sm text-fg-muted">Reports to</span>
      <span className="flex h-10 items-center gap-2 rounded-tile border border-grout-strong bg-surface-1 pr-1 pl-2">
        <TileAvatar name={manager.name} color={manager.tileColor} size="xs" />
        <span className="min-w-0 flex-1 truncate text-md text-fg">{manager.name}</span>
        <button
          type="button"
          onClick={() => onChange(null)}
          aria-label={`Choose someone other than ${manager.name}`}
          className="grid size-8 shrink-0 cursor-pointer place-items-center rounded-[8px] text-fg-muted transition-colors duration-hover hover:bg-surface-3 hover:text-fg"
        >
          <X aria-hidden className="size-4" />
        </button>
      </span>
      <FieldMessages id={id} error={error} />
    </div>
  );
}
