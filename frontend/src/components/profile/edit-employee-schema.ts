import { z } from "@/lib/zod";

import type { Employee, EmployeeUpdate } from "@/lib/api/types";
import { parseSkills, skillsField } from "@/lib/people/skills";
import { GRADE_REQUIRED } from "@/lib/performance/grades";

/*
 * HR corrects a person's record: the name they go by, title, grade, skills
 * and work email. Job moves (department, manager, office) are transfers,
 * which keep history, so they are not edited here.
 */

const EMAIL_SHAPE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

export const editEmployeeSchema = z.object({
  preferred_name: z.string().trim().max(100, "Keep this to 100 characters or fewer."),
  title: z.string().trim().min(1, "Enter their job title.").max(120, "Keep this to 120 characters or fewer."),
  grade: z.string().trim().min(1, GRADE_REQUIRED).max(20, "Keep this to 20 characters or fewer."),
  work_email: z
    .string()
    .trim()
    .min(1, "Enter their work email.")
    .max(254, "Keep this to 254 characters or fewer.")
    .regex(EMAIL_SHAPE, "Enter an email such as name@example.com."),
  skills: skillsField(),
});

export type EditInput = z.input<typeof editEmployeeSchema>;
export type EditValues = z.output<typeof editEmployeeSchema>;
type EditField = keyof EditInput;

const EDIT_FIELDS: ReadonlySet<string> = new Set(Object.keys(editEmployeeSchema.shape));

function isEditField(name: string): name is EditField {
  return EDIT_FIELDS.has(name);
}

/** The form field an API field name belongs to, or null when the form has no such field. */
export function editFieldFor(apiField: string): EditField | null {
  return isEditField(apiField) ? apiField : null;
}

/** The form filled in from the record as it is now. */
export function formForEmployee(employee: Employee): EditInput {
  return {
    preferred_name: employee.preferred_name ?? "",
    title: employee.title,
    grade: employee.grade,
    work_email: employee.work_email,
    skills: employee.skills.join(", "),
  };
}

/** Only what changed is sent, so the audit log records exactly what HR corrected. */
export function changedFields(employee: Employee, values: EditValues): EmployeeUpdate {
  const change: EmployeeUpdate = {};
  const preferred = values.preferred_name === "" ? null : values.preferred_name;
  if (preferred !== (employee.preferred_name ?? null)) {
    change.preferred_name = preferred;
  }
  if (values.title !== employee.title) {
    change.title = values.title;
  }
  if (values.grade !== employee.grade) {
    change.grade = values.grade;
  }
  if (values.work_email !== employee.work_email) {
    change.work_email = values.work_email;
  }
  const skills = parseSkills(values.skills);
  if (skills.join("\n") !== employee.skills.join("\n")) {
    change.skills = skills;
  }
  return change;
}
