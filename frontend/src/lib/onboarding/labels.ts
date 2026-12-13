import { EMPLOYMENT_TYPE_LABELS } from "@/lib/people/labels";

import type { ChecklistKind, ChecklistStatus, OwnerRole, TaskStatus, TemplateView } from "./types";

/*
 * How the onboarding pages name things. Each status has a word and a tone;
 * the components add an icon, so no status is ever told by colour alone.
 */

export type Tone = "neutral" | "brand" | "success" | "warning" | "danger";

export const CHECKLIST_KIND: Record<ChecklistKind, { label: string; anchor: string }> = {
  onboarding: { label: "Onboarding", anchor: "the joining day" },
  offboarding: { label: "Offboarding", anchor: "the last working day" },
};

export const CHECKLIST_STATUS: Record<ChecklistStatus, { label: string; tone: Tone }> = {
  active: { label: "In progress", tone: "brand" },
  completed: { label: "Completed", tone: "success" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};

export const TASK_STATUS: Record<TaskStatus, { label: string; tone: Tone }> = {
  open: { label: "Open", tone: "neutral" },
  done: { label: "Done", tone: "success" },
  skipped: { label: "Skipped", tone: "neutral" },
};

/** Owners in the order the checklist page lists them. */
export const OWNER_ORDER: readonly OwnerRole[] = ["hr", "it", "manager", "employee"];

/** Who each owner role is: its name, and who may tick its tasks. */
export const OWNER_ROLE: Record<OwnerRole, { label: string; who: string }> = {
  hr: { label: "HR", who: "Anyone in HR can tick these." },
  it: { label: "IT", who: "Any admin can tick these: Verve has no separate IT role." },
  manager: { label: "Manager", who: "The manager they had when the checklist began, or HR when they had none." },
  employee: { label: "The person", who: "The tasks the person ticks themselves." },
};

/** Who a template is for, in words: "Offboarding · Engineering · Full time". */
export function templateScope(template: Pick<TemplateView, "kind" | "department" | "employmentType">): string {
  return [
    CHECKLIST_KIND[template.kind].label,
    template.department?.name ?? "Every department",
    template.employmentType ? EMPLOYMENT_TYPE_LABELS[template.employmentType] : "Every employment type",
  ].join(" · ");
}
