import type { EmploymentType } from "@/lib/api/types";
import { z } from "@/lib/zod";

import type { ChecklistKind, OwnerRole, TaskAction, TemplateTaskView, TemplateView } from "./types";

/*
 * The template editor's two forms: a template (its kind, the department and
 * employment type it is for, and its name), and a template's task (title,
 * owner, when it falls due, and for one IT task of an offboarding template,
 * turning the leaver's sign-in off). Once made, a template's kind,
 * department and employment type stay: it can be renamed or switched off.
 */

const KINDS = ["onboarding", "offboarding"] as const satisfies readonly ChecklistKind[];
const OWNERS = ["hr", "it", "manager", "employee"] as const satisfies readonly OwnerRole[];
const EMPLOYMENT_TYPES = ["full_time", "part_time", "contract", "intern"] as const satisfies readonly EmploymentType[];

export const TEMPLATE_NAME_MAX = 80;
export const TASK_TITLE_MAX = 120;
export const TASK_DESCRIPTION_MAX = 1_000;
/** How far from the joining or last working day a task may fall due. */
export const DAYS_BEFORE_MAX = 90;
export const DAYS_AFTER_MAX = 180;

export const templateFormSchema = z.object({
  name: z
    .string()
    .trim()
    .min(3, "Give the template a name of at least 3 characters.")
    .max(TEMPLATE_NAME_MAX, `Keep the name to ${TEMPLATE_NAME_MAX} characters or fewer.`),
  kind: z.enum(KINDS),
  /** "" for every department. */
  department_id: z.string(),
  /** "" for every employment type. */
  employment_type: z.union([z.literal(""), z.enum(EMPLOYMENT_TYPES)]),
  active: z.boolean(),
});

export type TemplateFormInput = z.input<typeof templateFormSchema>;
export type TemplateFormValues = z.output<typeof templateFormSchema>;

export function emptyTemplateForm(kind: ChecklistKind = "onboarding"): TemplateFormInput {
  return { name: "", kind, department_id: "", employment_type: "", active: true };
}

export function templateFormFor(template: TemplateView): TemplateFormInput {
  return {
    name: template.name,
    kind: template.kind,
    department_id: template.department?.id ?? "",
    employment_type: template.employmentType ?? "",
    active: template.active,
  };
}

/** What creating a template sends. */
export interface TemplateCreateBody {
  name: string;
  kind: ChecklistKind;
  department_id: string | null;
  employment_type: EmploymentType | null;
}

export function templateCreateBody(values: TemplateFormValues): TemplateCreateBody {
  return {
    name: values.name,
    kind: values.kind,
    department_id: values.department_id || null,
    employment_type: values.employment_type || null,
  };
}

/** What editing a template can change: its name, and whether new checklists use it. */
export type TemplatePatch = Partial<{ name: string; active: boolean }>;

export function templateChanges(template: TemplateView, values: TemplateFormValues): TemplatePatch {
  const patch: TemplatePatch = {};
  if (values.name !== template.name) {
    patch.name = values.name;
  }
  if (values.active !== template.active) {
    patch.active = values.active;
  }
  return patch;
}

/** When a task falls due, as the form asks it: some days before, on, or some days after the day. */
export type Timing = "before" | "on" | "after";

const DAYS_HINT = "Enter a whole number of days, such as 3.";

/**
 * The task form for a template. `actionTaken` is true when another task of
 * the template already turns the sign-in off: a template has one such task at most.
 */
export function templateTaskFormSchema(kind: ChecklistKind, actionTaken: boolean) {
  return z
    .object({
      title: z
        .string()
        .trim()
        .min(3, "Give the task a title of at least 3 characters.")
        .max(TASK_TITLE_MAX, `Keep the title to ${TASK_TITLE_MAX} characters or fewer.`),
      description: z.string().trim().max(TASK_DESCRIPTION_MAX, "Keep the description to 1,000 characters or fewer."),
      owner_role: z.enum(OWNERS),
      timing: z.enum(["before", "on", "after"]),
      days: z.string().trim(),
      revoke_access: z.boolean(),
    })
    .superRefine((values, context) => {
      if (values.timing === "on") {
        return;
      }
      const most = values.timing === "before" ? DAYS_BEFORE_MAX : DAYS_AFTER_MAX;
      if (!/^\d{1,3}$/.test(values.days)) {
        context.addIssue({ code: "custom", path: ["days"], message: DAYS_HINT });
      } else if (Number(values.days) < 1 || Number(values.days) > most) {
        context.addIssue({ code: "custom", path: ["days"], message: `Enter from 1 to ${most} days ${values.timing} the day.` });
      }
    })
    .transform((values) => ({
      title: values.title,
      description: values.description || null,
      owner_role: values.owner_role,
      due_offset_days: dueOffset(values.timing, Number(values.days)),
      action: canRevokeAccess(kind, values.owner_role, actionTaken) && values.revoke_access ? ("revoke_access" as const) : null,
    }));
}

export type TemplateTaskFormInput = z.input<ReturnType<typeof templateTaskFormSchema>>;
export type TemplateTaskFormValues = z.output<ReturnType<typeof templateTaskFormSchema>>;

/** Only an IT task of an offboarding template turns the sign-in off, and only one per template. */
export function canRevokeAccess(kind: ChecklistKind, owner: OwnerRole, actionTaken: boolean): boolean {
  return kind === "offboarding" && owner === "it" && !actionTaken;
}

function dueOffset(timing: Timing, days: number): number {
  if (timing === "on") {
    return 0;
  }
  return timing === "before" ? -days : days;
}

export function emptyTemplateTaskForm(kind: ChecklistKind): TemplateTaskFormInput {
  return { title: "", description: "", owner_role: kind === "onboarding" ? "hr" : "employee", timing: "on", days: "", revoke_access: false };
}

export function templateTaskFormFor(task: TemplateTaskView): TemplateTaskFormInput {
  const days = Math.abs(task.dueOffsetDays);
  return {
    title: task.title,
    description: task.description ?? "",
    owner_role: task.ownerRole,
    timing: task.dueOffsetDays === 0 ? "on" : task.dueOffsetDays < 0 ? "before" : "after",
    days: days === 0 ? "" : String(days),
    revoke_access: task.action === "revoke_access",
  };
}

/** Whether another task of `template` than `taskId` already turns the sign-in off. */
export function actionTakenBesides(template: TemplateView, taskId: string | null): boolean {
  return template.tasks.some((task) => task.action !== null && task.id !== taskId);
}

/** What editing a task sends: only what changed. */
export type TemplateTaskPatch = Partial<{
  title: string;
  description: string | null;
  owner_role: OwnerRole;
  due_offset_days: number;
  action: TaskAction | null;
}>;

export function templateTaskChanges(task: TemplateTaskView, values: TemplateTaskFormValues): TemplateTaskPatch {
  const patch: TemplateTaskPatch = {};
  if (values.title !== task.title) {
    patch.title = values.title;
  }
  if (values.description !== task.description) {
    patch.description = values.description;
  }
  if (values.owner_role !== task.ownerRole) {
    patch.owner_role = values.owner_role;
  }
  if (values.due_offset_days !== task.dueOffsetDays) {
    patch.due_offset_days = values.due_offset_days;
  }
  if (values.action !== task.action) {
    patch.action = values.action;
  }
  return patch;
}

type TemplateField = keyof TemplateFormInput;
type TemplateTaskField = keyof TemplateTaskFormInput;

const TEMPLATE_FIELDS: ReadonlySet<string> = new Set<TemplateField>(["name", "kind", "department_id", "employment_type", "active"]);

/** The template form's field for a field the API named, or null when the form has none. */
export function templateFieldFor(apiField: string): TemplateField | null {
  return TEMPLATE_FIELDS.has(apiField) ? (apiField as TemplateField) : null;
}

const TASK_FIELDS: ReadonlyMap<string, TemplateTaskField> = new Map([
  ["title", "title"],
  ["description", "description"],
  ["owner_role", "owner_role"],
  ["due_offset_days", "days"],
  ["action", "revoke_access"],
]);

/** The task form's field for a field the API named, or null when the form has none. */
export function templateTaskFieldFor(apiField: string): TemplateTaskField | null {
  return TASK_FIELDS.get(apiField) ?? null;
}

/** Where a 409 `template-exists` goes on the template form, and what it says. */
export const TEMPLATE_EXISTS = {
  field: "department_id",
  message: "There is a template for this kind of checklist, department and employment type already. Edit that one instead.",
} as const satisfies { field: TemplateField; message: string };
