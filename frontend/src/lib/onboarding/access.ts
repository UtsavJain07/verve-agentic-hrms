import { can, type Viewer } from "@/lib/session/viewer";

import type { ChecklistStatus, TaskView } from "./types";

/*
 * What the onboarding pages offer a viewer. These only shape the interface;
 * the API decides every request on its own (and says per task whether the
 * viewer may complete, reopen or skip it).
 */

/** HR and admins edit the templates checklists are made from. */
export function editsTemplates(viewer: Viewer): boolean {
  return can(viewer, "employee.write");
}

export interface TaskActions {
  complete: boolean;
  reopen: boolean;
  skip: boolean;
}

const NONE: TaskActions = { complete: false, reopen: false, skip: false };

/**
 * The buttons a task row shows, as the API allows them. A cancelled checklist
 * is a record only, and nobody ticks a task the system does itself (turning a
 * leaver's sign-in off).
 */
export function taskActions(task: Pick<TaskView, "status" | "action" | "canComplete" | "canSkip">, checklist: ChecklistStatus): TaskActions {
  if (checklist === "cancelled" || task.action !== null) {
    return NONE;
  }
  const open = task.status === "open";
  return { complete: open && task.canComplete, reopen: !open && task.canComplete, skip: open && task.canSkip };
}
