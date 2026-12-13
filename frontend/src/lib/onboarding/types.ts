import type { EmploymentType } from "@/lib/api/types";

/*
 * The onboarding pages' own view of checklists, their tasks and templates.
 * Components take these small shapes as props; lib/onboarding/mappers.ts
 * builds them from the API's answers, so the components never depend on how
 * the API happens to name a field.
 */

export type ChecklistKind = "onboarding" | "offboarding";
export type ChecklistStatus = "active" | "completed" | "cancelled";
export type TaskStatus = "open" | "done" | "skipped";
/** Who a task falls to: HR, IT (the admins), the person's manager, or the person. */
export type OwnerRole = "hr" | "it" | "manager" | "employee";
/** What the system does on its own: only turning a leaver's sign-in off. */
export type TaskAction = "revoke_access";

/** The person a checklist is for: a tile, a name and, where known, a title and department. */
export interface PersonView {
  id: string;
  name: string;
  /** The avatar tile's colour (#rrggbb); a neutral tile is drawn when it is empty. */
  tileColor: string;
  title: string | null;
  department: string | null;
}

/** Someone named on a task: who it is assigned to, or who closed it. */
export interface NamedRef {
  id: string;
  name: string;
}

/** A checklist as the board shows it. */
export interface ChecklistCardView {
  id: string;
  kind: ChecklistKind;
  status: ChecklistStatus;
  person: PersonView;
  /** "YYYY-MM-DD": the joining day, or the last working day. */
  anchorDate: string;
  /** Tasks closed: done or skipped. */
  done: number;
  total: number;
  /** Open tasks past their due date. */
  overdue: number;
  /** The open task due soonest, or null when nothing is open. */
  nextTask: { title: string; dueOn: string } | null;
}

export interface TaskView {
  id: string;
  title: string;
  description: string | null;
  ownerRole: OwnerRole;
  /** The person it is assigned to, or null when it falls to the owner role's group (HR, the admins). */
  assignee: NamedRef | null;
  /** "YYYY-MM-DD". */
  dueOn: string;
  /** Open and past its due date, by the office's calendar; the API works it out. */
  overdue: boolean;
  action: TaskAction | null;
  status: TaskStatus;
  /** Who closed it; null while open, and null with `doneAt` set when the system closed it. */
  doneBy: NamedRef | null;
  /** ISO date-time, or null while open. */
  doneAt: string | null;
  note: string | null;
  /** Whether the viewer may complete or reopen it; the API decides. */
  canComplete: boolean;
  /** Whether the viewer may skip it (HR and admins); the API decides. */
  canSkip: boolean;
  /** Its place among tasks due the same day. */
  sortOrder: number;
  /** For If-Match on complete, reopen and skip. */
  version: number;
}

export interface ChecklistView {
  id: string;
  kind: ChecklistKind;
  status: ChecklistStatus;
  person: PersonView;
  anchorDate: string;
  /** ISO date-time, or null until every task is closed. */
  completedAt: string | null;
  /** Tasks closed: done or skipped. */
  done: number;
  total: number;
  /** Open tasks past their due date. */
  overdue: number;
  /** In the API's order: by due date and the template's order. */
  tasks: TaskView[];
}

/** One of the viewer's open tasks, with the checklist it belongs to. */
export interface MyTaskView extends TaskView {
  checklistId: string;
  kind: ChecklistKind;
  person: PersonView;
}

export interface TemplateTaskView {
  id: string;
  title: string;
  description: string | null;
  ownerRole: OwnerRole;
  /** Days from the joining or last working day: negative before it, positive after. */
  dueOffsetDays: number;
  action: TaskAction | null;
  sortOrder: number;
  version: number;
}

export interface TemplateView {
  id: string;
  kind: ChecklistKind;
  name: string;
  /** Null: every department. */
  department: NamedRef | null;
  /** Null: every employment type. */
  employmentType: EmploymentType | null;
  active: boolean;
  /** In the template's order. */
  tasks: TemplateTaskView[];
  version: number;
}
