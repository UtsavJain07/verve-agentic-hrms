import { daysBetween, formatDate } from "@/lib/people/dates";

import { CHECKLIST_KIND, OWNER_ORDER } from "./labels";
import type { ChecklistKind, OwnerRole, TaskView } from "./types";

/*
 * A checklist's progress and its dates in words. A task is closed once it is
 * done or skipped. The API says which tasks are overdue and counts them;
 * "today", where a date is put in words, is the API's date (the office's
 * calendar), never the browser's.
 */

export function isClosed(task: Pick<TaskView, "status">): boolean {
  return task.status !== "open";
}

/** Done and skipped tasks: what a group counts as finished. */
export function closedCount(tasks: readonly Pick<TaskView, "status">[]): number {
  return tasks.filter(isClosed).length;
}

export interface OwnerGroup<T> {
  role: OwnerRole;
  tasks: T[];
}

/** Tasks by owner, HR first and the person last; within a group by due date, then the template's order. Empty groups are left out. */
export function groupByOwner<T extends Pick<TaskView, "ownerRole" | "dueOn" | "sortOrder">>(tasks: readonly T[]): OwnerGroup<T>[] {
  return OWNER_ORDER.map((role) => ({
    role,
    tasks: tasks.filter((task) => task.ownerRole === role).sort((a, b) => a.dueOn.localeCompare(b.dueOn) || a.sortOrder - b.sortOrder),
  })).filter((group) => group.tasks.length > 0);
}

/** "3 of 8 tasks closed", "No tasks yet". */
export function progressText(closed: number, total: number): string {
  if (total === 0) {
    return "No tasks yet";
  }
  return `${closed} of ${total} task${total === 1 ? "" : "s"} closed`;
}

function dayCount(days: number): string {
  return `${days} day${days === 1 ? "" : "s"}`;
}

/** "3 days before the joining day", "On the last working day", "1 day after the joining day". */
export function dueOffsetText(days: number, kind: ChecklistKind): string {
  const anchor = CHECKLIST_KIND[kind].anchor;
  if (days === 0) {
    return `On ${anchor}`;
  }
  return days < 0 ? `${dayCount(-days)} before ${anchor}` : `${dayCount(days)} after ${anchor}`;
}

/** "Due today", "Due tomorrow", "Due yesterday", "Due 5 Jan 2027". */
export function dueText(dueOn: string, today: string): string {
  switch (daysBetween(today, dueOn)) {
    case 0:
      return "Due today";
    case 1:
      return "Due tomorrow";
    case -1:
      return "Due yesterday";
    default:
      return `Due ${formatDate(dueOn)}`;
  }
}

/** "Joins 4 Jan 2027", "Joined 4 Jan 2027", "Last working day 31 Jan 2027", "Left 31 Jan 2027". */
export function anchorText(kind: ChecklistKind, anchorDate: string, today: string): string {
  const date = formatDate(anchorDate);
  if (kind === "onboarding") {
    return anchorDate > today ? `Joins ${date}` : `Joined ${date}`;
  }
  return anchorDate >= today ? `Last working day ${date}` : `Left ${date}`;
}

/* The offices are all in India, so a moment is shown as the date it was there. */
const OFFICE_DAY = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" });

/** "5 Jan 2027": the office's date at an ISO moment, such as when a task was closed. */
export function formatOfficeDay(timestamp: string): string {
  const instant = Date.parse(timestamp);
  return Number.isNaN(instant) ? timestamp : OFFICE_DAY.format(instant);
}

/** "Done by Asha Pillai on 5 Jan 2027", "Done by Verve on 2 Feb 2027" (the system), "Skipped by …". */
export function closedText(task: Pick<TaskView, "status" | "doneBy" | "doneAt">): string | null {
  if (task.status === "open" || task.doneAt === null) {
    return null;
  }
  const verb = task.status === "done" ? "Done" : "Skipped";
  return `${verb} by ${task.doneBy?.name ?? "Verve"} on ${formatOfficeDay(task.doneAt)}`;
}

/** Who a task falls to: the person it is assigned to, or its owner role's group. */
export function ownerText(task: Pick<TaskView, "assignee" | "ownerRole">): string {
  if (task.assignee) {
    return task.assignee.name;
  }
  return task.ownerRole === "it" ? "Any admin" : "Anyone in HR";
}
