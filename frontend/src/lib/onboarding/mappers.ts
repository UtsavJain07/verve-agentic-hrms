import type { EmploymentType } from "@/lib/api/types";

import type {
  ChecklistCardView,
  ChecklistKind,
  ChecklistStatus,
  ChecklistView,
  MyTaskView,
  NamedRef,
  OwnerRole,
  PersonView,
  TaskAction,
  TaskStatus,
  TaskView,
  TemplateTaskView,
  TemplateView,
} from "./types";

/*
 * From the API's answers to the pages' view models. Each "source" below
 * lists exactly the fields a view reads, named as the API names them; the
 * generated schema types fit them as long as those fields exist.
 */

/** A person as the API refers to them (an employee card, or a smaller reference). */
export interface PersonSource {
  id: string;
  name: string;
  tile_color?: string | null;
  title?: string | null;
  department?: { name: string } | null;
}

/** Someone named on a record: an employee (an assignee) or a user (who closed a task), by id and name. */
export interface RefSource {
  id: string;
  name: string;
}

export interface ChecklistCardSource {
  id: string;
  kind: ChecklistKind;
  status: ChecklistStatus;
  employee: PersonSource;
  anchor_date: string;
  /** Done and skipped tasks. */
  done: number;
  total: number;
  overdue: number;
  next_task: { title: string; due_on: string } | null;
}

/** A checklist's task; every task also says which checklist it is on and whose it is. */
export interface ChecklistTaskSource {
  id: string;
  checklist_id: string;
  kind: ChecklistKind;
  employee: PersonSource;
  title: string;
  description: string | null;
  owner_role: OwnerRole;
  /** Null: the owner role's group. */
  assignee: RefSource | null;
  due_on: string;
  overdue: boolean;
  action: TaskAction | null;
  status: TaskStatus;
  done_by: RefSource | null;
  done_at: string | null;
  note: string | null;
  can_complete: boolean;
  can_skip: boolean;
  sort_order: number;
  version: number;
}

export interface ChecklistSource {
  id: string;
  kind: ChecklistKind;
  status: ChecklistStatus;
  employee: PersonSource;
  anchor_date: string;
  completed_at: string | null;
  done: number;
  total: number;
  overdue: number;
  tasks: ChecklistTaskSource[];
}

export interface TemplateTaskSource {
  id: string;
  title: string;
  description: string | null;
  owner_role: OwnerRole;
  due_offset_days: number;
  action: TaskAction | null;
  sort_order: number;
  version: number;
}

export interface ChecklistTemplateSource {
  id: string;
  kind: ChecklistKind;
  name: string;
  /** Null: every department. */
  department: RefSource | null;
  /** Null: every employment type. */
  employment_type: EmploymentType | null;
  active: boolean;
  tasks: TemplateTaskSource[];
  version: number;
}

export function toPersonView(person: PersonSource): PersonView {
  return {
    id: person.id,
    name: person.name,
    tileColor: person.tile_color ?? "",
    title: person.title ?? null,
    department: person.department?.name ?? null,
  };
}

function toRef(source: RefSource | null | undefined): NamedRef | null {
  return source ? { id: source.id, name: source.name } : null;
}

export function toChecklistCardView(source: ChecklistCardSource): ChecklistCardView {
  return {
    id: source.id,
    kind: source.kind,
    status: source.status,
    person: toPersonView(source.employee),
    anchorDate: source.anchor_date,
    done: source.done,
    total: source.total,
    overdue: source.overdue,
    nextTask: source.next_task ? { title: source.next_task.title, dueOn: source.next_task.due_on } : null,
  };
}

export function toTaskView(source: ChecklistTaskSource): TaskView {
  return {
    id: source.id,
    title: source.title,
    description: source.description || null,
    ownerRole: source.owner_role,
    assignee: toRef(source.assignee),
    dueOn: source.due_on,
    overdue: source.overdue,
    action: source.action,
    status: source.status,
    doneBy: toRef(source.done_by),
    doneAt: source.done_at,
    note: source.note || null,
    canComplete: source.can_complete,
    canSkip: source.can_skip,
    sortOrder: source.sort_order,
    version: source.version,
  };
}

export function toChecklistView(source: ChecklistSource): ChecklistView {
  return {
    id: source.id,
    kind: source.kind,
    status: source.status,
    person: toPersonView(source.employee),
    anchorDate: source.anchor_date,
    completedAt: source.completed_at,
    done: source.done,
    total: source.total,
    overdue: source.overdue,
    tasks: source.tasks.map(toTaskView),
  };
}

/** One of the viewer's open tasks, with the checklist it is on and whose checklist that is. */
export function toMyTaskView(source: ChecklistTaskSource): MyTaskView {
  return { ...toTaskView(source), checklistId: source.checklist_id, kind: source.kind, person: toPersonView(source.employee) };
}

export function toTemplateTaskView(source: TemplateTaskSource): TemplateTaskView {
  return {
    id: source.id,
    title: source.title,
    description: source.description || null,
    ownerRole: source.owner_role,
    dueOffsetDays: source.due_offset_days,
    action: source.action,
    sortOrder: source.sort_order,
    version: source.version,
  };
}

export function toTemplateView(source: ChecklistTemplateSource): TemplateView {
  return {
    id: source.id,
    kind: source.kind,
    name: source.name,
    department: toRef(source.department),
    employmentType: source.employment_type,
    active: source.active,
    tasks: source.tasks.map(toTemplateTaskView).sort((a, b) => a.sortOrder - b.sortOrder),
    version: source.version,
  };
}
