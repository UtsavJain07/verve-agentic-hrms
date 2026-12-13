"use client";

import Link from "next/link";
import { CircleCheck } from "lucide-react";

import { TileAvatar } from "@/components/verve/tile-avatar";
import { CHECKLIST_KIND, OWNER_ROLE } from "@/lib/onboarding/labels";
import { dueText } from "@/lib/onboarding/progress";
import type { MyTaskView } from "@/lib/onboarding/types";

import { OverdueBadge } from "./badges";

export interface MyTasksProps {
  /** The viewer's open tasks, their groups' included, soonest due first. */
  tasks: readonly MyTaskView[];
  today: string;
}

/** The viewer's open tasks above the board, each leading to its checklist. */
export function MyTasks({ tasks, today }: MyTasksProps) {
  return (
    <section aria-labelledby="my-tasks-heading" className="flex flex-col gap-4" data-testid="my-tasks">
      <header className="flex items-baseline gap-3">
        <h2 id="my-tasks-heading" className="text-xl text-fg">
          My tasks
        </h2>
        {tasks.length > 0 && (
          <span className="text-md text-fg-muted tabular-nums" data-testid="my-tasks-count">
            {tasks.length} open
          </span>
        )}
      </header>
      {tasks.length === 0 ? (
        <p className="flex items-center gap-2 text-md text-fg-muted">
          <CircleCheck aria-hidden className="size-4 text-jade" />
          Nothing is waiting for you.
        </p>
      ) : (
        <ul className="flex flex-col divide-y divide-grout overflow-hidden rounded-card border border-grout bg-surface-1">
          {tasks.map((task) => (
            <li key={task.id} className="relative flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 hover:bg-surface-2">
              <TileAvatar name={task.person.name} color={task.person.tileColor} size="sm" />
              <div className="flex min-w-0 flex-1 flex-col">
                <Link
                  href={`/app/onboarding/${task.checklistId}`}
                  className="truncate rounded-tile text-md text-fg after:absolute after:inset-0 hover:text-terracotta"
                >
                  {task.title}
                </Link>
                <span className="truncate text-sm text-fg-muted">
                  {task.person.name} · {CHECKLIST_KIND[task.kind].label}
                  {task.assignee === null && ` · for ${OWNER_ROLE[task.ownerRole].label}`}
                </span>
              </div>
              <span className="flex items-center gap-2 text-sm text-fg-muted">
                {dueText(task.dueOn, today)}
                {task.overdue && <OverdueBadge />}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
