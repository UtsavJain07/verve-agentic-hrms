"use client";

import { CalendarDays, CircleCheck, KeyRound, RotateCcw, SkipForward, UserRound } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { TaskActions } from "@/lib/onboarding/access";
import { closedText, dueText, ownerText } from "@/lib/onboarding/progress";
import type { TaskView } from "@/lib/onboarding/types";
import { cn } from "@/lib/utils";

import { OverdueBadge, TaskStatusBadge } from "./badges";

/** What the row's buttons ask for; `trigger` takes focus back when a dialog closes. */
export interface TaskHandlers {
  onComplete?: (task: TaskView, trigger: HTMLElement) => void;
  onReopen?: (task: TaskView, trigger: HTMLElement) => void;
  onSkip?: (task: TaskView, trigger: HTMLElement) => void;
}

export interface TaskRowProps extends TaskHandlers {
  task: TaskView;
  actions: TaskActions;
  today: string;
  /** While a request about this task is on its way. */
  pending?: boolean;
}

/**
 * One task of a checklist: what it is, who it falls to and when, its status,
 * who closed it and their note, and the buttons the viewer may use on it.
 */
export function TaskRow({ task, actions, today, pending = false, onComplete, onReopen, onSkip }: TaskRowProps) {
  const closed = closedText(task);
  const titleId = `task-${task.id}`;

  return (
    <li
      aria-labelledby={titleId}
      data-testid="task-row"
      data-task-id={task.id}
      data-status={task.status}
      className="flex flex-col gap-3 px-4 py-4 sm:flex-row sm:items-start sm:justify-between sm:gap-6"
    >
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <p id={titleId} className={cn("text-md break-words text-fg", task.status !== "open" && "text-fg-muted line-through decoration-grout-strong")}>
            {task.title}
          </p>
          <TaskStatusBadge status={task.status} />
          {task.overdue && <OverdueBadge />}
        </div>
        {task.description && <p className="max-w-prose text-sm whitespace-pre-line text-fg-muted">{task.description}</p>}
        <p className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-fg-muted">
          <span className="flex items-center gap-1.5">
            <CalendarDays aria-hidden className="size-3.5" />
            {dueText(task.dueOn, today)}
          </span>
          <span className="flex items-center gap-1.5">
            <UserRound aria-hidden className="size-3.5" />
            {ownerText(task)}
          </span>
        </p>
        {task.action === "revoke_access" && task.status === "open" && (
          <p className="flex items-start gap-1.5 text-sm text-fg-muted">
            <KeyRound aria-hidden className="mt-0.5 size-3.5 shrink-0" />
            Verve ticks this itself when it turns the sign-in off, the night after the last working day.
          </p>
        )}
        {closed && <p className="text-sm text-fg-muted">{closed}</p>}
        {task.note && (
          <blockquote className="max-w-prose border-l-2 border-grout-strong pl-3 text-sm whitespace-pre-line text-fg">{task.note}</blockquote>
        )}
      </div>

      {(actions.complete || actions.reopen || actions.skip) && (
        <div className="flex shrink-0 flex-wrap gap-2">
          {actions.complete && onComplete && (
            <Button
              type="button"
              size="sm"
              disabled={pending}
              onClick={(event) => onComplete(task, event.currentTarget)}
              aria-label={`Complete “${task.title}”`}
            >
              <CircleCheck aria-hidden />
              Complete
            </Button>
          )}
          {actions.skip && onSkip && (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              disabled={pending}
              onClick={(event) => onSkip(task, event.currentTarget)}
              aria-label={`Skip “${task.title}”`}
            >
              <SkipForward aria-hidden />
              Skip
            </Button>
          )}
          {actions.reopen && onReopen && (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              disabled={pending}
              onClick={(event) => onReopen(task, event.currentTarget)}
              aria-label={`Reopen “${task.title}”`}
            >
              <RotateCcw aria-hidden />
              Reopen
            </Button>
          )}
        </div>
      )}
    </li>
  );
}
