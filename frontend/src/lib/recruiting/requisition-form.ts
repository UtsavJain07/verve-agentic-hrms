import { z } from "@/lib/zod";

import type { EmploymentType } from "@/lib/api/types";
import type { GradeOption } from "@/lib/performance/grades";

import type { PersonChoice, RequisitionView } from "./types";

/*
 * The requisition drawer's form: its fields, the checks that run before
 * anything is sent, and the request bodies. The limits are the API's own
 * (titles of 3–120 characters, descriptions up to 20,000, 1–50 openings, and
 * a grade band given with both ends or neither, the lowest ranking at or below
 * the highest), so the form rarely accepts what the API would refuse; when it
 * does, the API's answer is shown on the field.
 */

export const TITLE_MAX = 120;
export const DESCRIPTION_MAX = 20_000;
export const OPENINGS_MAX = 50;
export const GRADE_MAX = 20;

export const EMPLOYMENT_TYPES = ["full_time", "part_time", "contract", "intern"] as const satisfies readonly EmploymentType[];

/** The hiring manager as the people search finds them; only the id is sent. */
export type HiringManagerChoice = PersonChoice;

const OPENINGS_HINT = `Enter a whole number from 1 to ${OPENINGS_MAX}.`;
const GRADE_TOO_LONG = `Keep a grade to ${GRADE_MAX} characters or fewer.`;

export interface RequisitionFormContext {
  /** The grade ladder; empty while the install has none, when any short label is accepted. */
  grades: readonly GradeOption[];
  /** How many people the job has hired: its openings cannot go below that. 0 for a new job. */
  hired: number;
  /** The band the job has now, kept even when it is not on the ladder (set before the ladder existed). */
  kept?: { gradeFrom: string | null; gradeTo: string | null };
}

type End = "grade_from" | "grade_to";

export function requisitionFormSchema({ grades, hired, kept }: RequisitionFormContext) {
  const rankOf = (code: string) => grades.find((grade) => grade.code === code)?.rank ?? null;
  const keptValue: Record<End, string> = { grade_from: kept?.gradeFrom ?? "", grade_to: kept?.gradeTo ?? "" };

  return z
    .object({
      title: z.string().trim().min(3, "Name the job in at least 3 characters.").max(TITLE_MAX, `Keep the title to ${TITLE_MAX} characters or fewer.`),
      department_id: z.string().min(1, "Choose a department."),
      location_id: z.string().min(1, "Choose an office."),
      employment_type: z.enum(EMPLOYMENT_TYPES),
      /** "" for no band. */
      grade_from: z.string().trim().max(GRADE_MAX, GRADE_TOO_LONG),
      grade_to: z.string().trim().max(GRADE_MAX, GRADE_TOO_LONG),
      openings: z.coerce.number<string>({ error: OPENINGS_HINT }).int(OPENINGS_HINT).min(1, OPENINGS_HINT).max(OPENINGS_MAX, OPENINGS_HINT),
      hiring_manager: z.custom<HiringManagerChoice>().nullable(),
      description_md: z.string().trim().min(1, "Describe the job.").max(DESCRIPTION_MAX, "Keep the description to 20,000 characters or fewer."),
    })
    .superRefine((values, context) => {
      const issue = (path: string, message: string) => context.addIssue({ code: "custom", path: [path], message });
      if (values.hiring_manager === null) {
        issue("hiring_manager", "Choose the hiring manager.");
      }
      if (values.openings < hired) {
        issue("openings", `This job has hired ${hired} already, so it needs at least ${hired} openings.`);
      }
      if ((values.grade_from === "") !== (values.grade_to === "")) {
        const missing: End = values.grade_from === "" ? "grade_from" : "grade_to";
        issue(missing, missing === "grade_from" ? "Give the lowest grade too, or leave both empty." : "Give the highest grade too, or leave both empty.");
        return;
      }
      if (grades.length === 0 || values.grade_from === "") {
        return;
      }
      // While the ladder has grades, the API takes only those, except the band the job already has.
      const offLadder = (["grade_from", "grade_to"] as const).filter((end) => rankOf(values[end]) === null && values[end] !== keptValue[end]);
      offLadder.forEach((end) => issue(end, "Choose a grade from the ladder."));
      const fromRank = rankOf(values.grade_from);
      const toRank = rankOf(values.grade_to);
      if (offLadder.length === 0 && fromRank !== null && toRank !== null && fromRank > toRank) {
        issue("grade_to", "The highest grade must rank at or above the lowest.");
      }
    });
}

export type RequisitionFormInput = z.input<ReturnType<typeof requisitionFormSchema>>;
export type RequisitionFormValues = z.output<ReturnType<typeof requisitionFormSchema>>;
export type RequisitionField = keyof RequisitionFormInput;

/** A job as the API takes it on create, and (field by field) on edit. */
export interface RequisitionFields {
  title: string;
  department_id: string;
  location_id: string;
  employment_type: EmploymentType;
  grade_from: string | null;
  grade_to: string | null;
  openings: number;
  hiring_manager_id: string;
  description_md: string;
}

/** A new job's form; a manager's own jobs have them as hiring manager. */
export function emptyRequisitionForm(hiringManager: HiringManagerChoice | null): RequisitionFormInput {
  return {
    title: "",
    department_id: "",
    location_id: "",
    employment_type: "full_time",
    grade_from: "",
    grade_to: "",
    openings: "1",
    hiring_manager: hiringManager,
    description_md: "",
  };
}

/** The form filled in from an existing job, to edit it. */
export function requisitionFormFor(requisition: RequisitionView): RequisitionFormInput {
  return {
    title: requisition.title,
    department_id: requisition.departmentId,
    location_id: requisition.locationId,
    employment_type: requisition.employmentType,
    grade_from: requisition.gradeFrom ?? "",
    grade_to: requisition.gradeTo ?? "",
    openings: String(requisition.openings),
    // The job names its manager without a title or tile; the picker shows the name alone until someone else is chosen.
    hiring_manager: { id: requisition.hiringManager.id, name: requisition.hiringManager.name, code: "", title: "", tile_color: "" },
    description_md: requisition.descriptionMd,
  };
}

/** The request body for a checked form. */
export function toRequisitionFields(values: RequisitionFormValues): RequisitionFields {
  return {
    title: values.title,
    department_id: values.department_id,
    location_id: values.location_id,
    employment_type: values.employment_type,
    grade_from: values.grade_from === "" ? null : values.grade_from,
    grade_to: values.grade_to === "" ? null : values.grade_to,
    openings: values.openings,
    // The checks refuse a form without one, so this is never the empty fallback.
    hiring_manager_id: values.hiring_manager?.id ?? "",
    description_md: values.description_md,
  };
}

/** Only the fields that differ from the job as saved, so an edit never sends back what it did not change. */
export function requisitionChanges(requisition: RequisitionView, values: RequisitionFormValues): Partial<RequisitionFields> {
  const next = toRequisitionFields(values);
  const saved: RequisitionFields = {
    title: requisition.title,
    department_id: requisition.departmentId,
    location_id: requisition.locationId,
    employment_type: requisition.employmentType,
    grade_from: requisition.gradeFrom,
    grade_to: requisition.gradeTo,
    openings: requisition.openings,
    hiring_manager_id: requisition.hiringManager.id,
    // The form trims what it sends, so a saved description is compared trimmed too.
    description_md: requisition.descriptionMd.trim(),
  };
  const keys = Object.keys(next) as (keyof RequisitionFields)[];
  return Object.fromEntries(keys.filter((key) => next[key] !== saved[key]).map((key) => [key, next[key]])) as Partial<RequisitionFields>;
}

const FORM_FIELDS: ReadonlySet<string> = new Set<RequisitionField>([
  "title",
  "department_id",
  "location_id",
  "employment_type",
  "grade_from",
  "grade_to",
  "openings",
  "hiring_manager",
  "description_md",
]);

/** The form field an API body field belongs to: the API's hiring_manager_id is the form's hiring_manager. */
export function requisitionFieldFor(apiField: string): RequisitionField | null {
  const field = apiField === "hiring_manager_id" ? "hiring_manager" : apiField;
  return FORM_FIELDS.has(field) ? (field as RequisitionField) : null;
}
