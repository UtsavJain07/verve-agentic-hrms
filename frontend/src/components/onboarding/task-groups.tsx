"use client";

import { taskActions } from "@/lib/onboarding/access";
import { OWNER_ROLE } from "@/lib/onboarding/labels";
import { closedCount, groupByOwner } from "@/lib/onboarding/progress";
import type { ChecklistView } from "@/lib/onboarding/types";

import { TaskRow, type TaskHandlers } from "./task-row";

export interface TaskGroupsProps extends TaskHandlers {
  checklist: ChecklistView;
  today: string;
  /** The task a request is on its way for, if any. */
  pendingTaskId?: string | null;
}

/**
 * A checklist's tasks by owner: HR, IT, the manager, then the person, each
 * group in due-date order with its own count of closed tasks.
 */
export function TaskGroups({ checklist, today, pendingTaskId = null, ...handlers }: TaskGroupsProps) {
  const groups = groupByOwner(checklist.tasks);
  if (groups.length === 0) {
    return <p className="rounded-card border border-dashed border-grout-strong px-4 py-8 text-center text-md text-fg-muted">This checklist has no tasks.</p>;
  }
  return (
    <div className="flex flex-col gap-8">
      {groups.map(({ role, tasks }) => {
        const headingId = `owner-${role}`;
        const label = role === "employee" ? checklist.person.name : OWNER_ROLE[role].label;
        return (
          <section key={role} aria-labelledby={headingId} className="flex flex-col gap-3" data-testid="task-group" data-owner={role}>
            <header className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
              <h3 id={headingId} className="text-lg text-fg">
                {label}
              </h3>
              <p className="text-sm text-fg-muted tabular-nums">
                {closedCount(tasks)} of {tasks.length} closed
              </p>
              <p className="w-full text-sm text-fg-muted">{OWNER_ROLE[role].who}</p>
            </header>
            <ul className="flex flex-col divide-y divide-grout overflow-hidden rounded-card border border-grout bg-surface-1">
              {tasks.map((task) => (
                <TaskRow
                  key={task.id}
                  task={task}
                  today={today}
                  actions={taskActions(task, checklist.status)}
                  pending={pendingTaskId === task.id}
                  {...handlers}
                />
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}
