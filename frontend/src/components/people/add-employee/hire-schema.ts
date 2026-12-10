import { z } from "zod";

import type { EmployeeCard, EmployeeCreate, EmploymentType, Role } from "@/lib/api/types";
import { parseSkills, skillsField } from "@/lib/people/skills";

/*
 * The "Add employee" form: its fields, the checks that run before anything
 * is sent, and the conversion into the API's EmployeeCreate. The limits match
 * the API's own, so the form rarely accepts what the API would refuse; when
 * it does, the API's answer is shown on the field (see add-employee-dialog.tsx).
 */

export const EMPLOYMENT_TYPES = ["full_time", "part_time", "contract", "intern"] as const satisfies readonly EmploymentType[];
export const ROLES = ["employee", "manager", "hr", "admin"] as const satisfies readonly Role[];

/** The grades in use, offered as suggestions; any short label is accepted. */
export const GRADE_SUGGESTIONS = ["L1", "L2", "L3", "L4", "L5", "L6", "L7", "L8", "L9"] as const;

/** The manager as the picker shows them; only the id is sent. */
export type ManagerChoice = Pick<EmployeeCard, "id" | "name" | "code" | "title" | "tile_color">;

function requiredText(maxLength: number, whenEmpty: string) {
  return z.string().trim().min(1, whenEmpty).max(maxLength, `Keep this to ${maxLength} characters or fewer.`);
}

/** Close to the API's own email check: something@something.something, with no spaces. */
const EMAIL_SHAPE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

export const hireFormSchema = z.object({
  first_name: requiredText(100, "Enter their first name."),
  last_name: requiredText(100, "Enter their last name."),
  preferred_name: z.string().trim().max(100, "Keep this to 100 characters or fewer."),
  work_email: z
    .string()
    .trim()
    .min(1, "Enter their work email.")
    .max(254, "Keep this to 254 characters or fewer.")
    .regex(EMAIL_SHAPE, "Enter an email such as name@example.com."),
  title: requiredText(120, "Enter their job title."),
  grade: requiredText(20, "Enter their grade, such as L3."),
  department_id: z.string().min(1, "Choose a department."),
  location_id: z.string().min(1, "Choose an office."),
  manager: z.custom<ManagerChoice>().nullable(),
  employment_type: z.enum(EMPLOYMENT_TYPES),
  join_date: z.iso.date("Enter their first working day."),
  skills: skillsField(),
  create_user: z.boolean(),
  role: z.enum(ROLES),
});

/** What the fields hold while someone types. */
export type HireFormInput = z.input<typeof hireFormSchema>;
/** What the checks hand over on submit: trimmed and known to be valid. */
export type HireFormValues = z.output<typeof hireFormSchema>;
export type HireField = keyof HireFormInput;

/** An empty form; the first working day starts at `today`. */
export function emptyHireForm(today: string): HireFormInput {
  return {
    first_name: "",
    last_name: "",
    preferred_name: "",
    work_email: "",
    title: "",
    grade: "",
    department_id: "",
    location_id: "",
    manager: null,
    employment_type: "full_time",
    join_date: today,
    skills: "",
    create_user: true,
    role: "employee",
  };
}

/** The request body for a checked form. */
export function toEmployeeCreate(values: HireFormValues): EmployeeCreate {
  return {
    first_name: values.first_name,
    last_name: values.last_name,
    preferred_name: values.preferred_name === "" ? null : values.preferred_name,
    work_email: values.work_email,
    title: values.title,
    grade: values.grade,
    department_id: values.department_id,
    location_id: values.location_id,
    manager_id: values.manager?.id ?? null,
    employment_type: values.employment_type,
    join_date: values.join_date,
    skills: parseSkills(values.skills),
    create_user: values.create_user,
    // Without a sign-in there is no role to give.
    role: values.create_user ? values.role : "employee",
  };
}

const HIRE_FIELDS: ReadonlySet<string> = new Set(Object.keys(hireFormSchema.shape));

function isHireField(name: string): name is HireField {
  return HIRE_FIELDS.has(name);
}

/** The form field an API field name belongs to: the API's manager_id is the form's manager. */
export function hireFieldFor(apiField: string): HireField | null {
  const field = apiField === "manager_id" ? "manager" : apiField;
  return isHireField(field) ? field : null;
}
