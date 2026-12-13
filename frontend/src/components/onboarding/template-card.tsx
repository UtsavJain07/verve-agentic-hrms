"use client";

import { CalendarDays, CircleOff, KeyRound, PenLine, Plus, Trash2, UserRound } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tile } from "@/components/verve/tile";
import { OWNER_ROLE, templateScope } from "@/lib/onboarding/labels";
import { dueOffsetText } from "@/lib/onboarding/progress";
import type { TemplateTaskView, TemplateView } from "@/lib/onboarding/types";

/** What the card's buttons ask for; `trigger` takes focus back when a dialog closes. */
export interface TemplateHandlers {
  onEdit?: (template: TemplateView, trigger: HTMLElement) => void;
  onAddTask?: (template: TemplateView, trigger: HTMLElement) => void;
  onEditTask?: (template: TemplateView, task: TemplateTaskView, trigger: HTMLElement) => void;
  onRemoveTask?: (template: TemplateView, task: TemplateTaskView, trigger: HTMLElement) => void;
}

export interface TemplateCardProps extends TemplateHandlers {
  template: TemplateView;
}

/**
 * A checklist template in the editor: who it is for, whether new checklists
 * use it, and its tasks in order with their owners and due days.
 */
export function TemplateCard({ template, onEdit, onAddTask, onEditTask, onRemoveTask }: TemplateCardProps) {
  const headingId = `template-${template.id}`;
  return (
    <Tile tilt={false} variant={template.active ? "glazed" : "outline"} className="h-full" data-testid="template-card" data-template-id={template.id}>
      <article aria-labelledby={headingId} className="flex h-full flex-col gap-5">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 flex-col gap-1">
            <h2 id={headingId} className="text-lg break-words text-fg">
              {template.name}
            </h2>
            <p className="text-sm text-fg-muted">{templateScope(template)}</p>
          </div>
          <div className="flex items-center gap-2">
            {!template.active && (
              <Badge tone="neutral">
                <CircleOff aria-hidden />
                Switched off
              </Badge>
            )}
            {onEdit && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={(event) => onEdit(template, event.currentTarget)}
                aria-label={`Edit template “${template.name}”`}
              >
                <PenLine aria-hidden />
                Edit
              </Button>
            )}
          </div>
        </header>

        {template.tasks.length === 0 ? (
          <p className="rounded-tile border border-dashed border-grout-strong px-3 py-2.5 text-sm text-fg-muted">
            No tasks yet. Checklists made from it get nothing until it has some.
          </p>
        ) : (
          <ol aria-label={`Tasks of “${template.name}”`} className="flex flex-col divide-y divide-grout rounded-tile border border-grout bg-surface-1">
            {template.tasks.map((task) => (
              <li key={task.id} className="flex flex-wrap items-start justify-between gap-3 px-3 py-3" data-testid="template-task">
                <div className="flex min-w-0 flex-1 flex-col gap-1">
                  <p className="text-md break-words text-fg">{task.title}</p>
                  <p className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-fg-muted">
                    <span className="flex items-center gap-1.5">
                      <UserRound aria-hidden className="size-3.5" />
                      {OWNER_ROLE[task.ownerRole].label}
                    </span>
                    <span className="flex items-center gap-1.5">
                      <CalendarDays aria-hidden className="size-3.5" />
                      {dueOffsetText(task.dueOffsetDays, template.kind)}
                    </span>
                  </p>
                  {task.action === "revoke_access" && (
                    <Badge tone="warning" className="mt-1">
                      <KeyRound aria-hidden />
                      Turns the sign-in off
                    </Badge>
                  )}
                </div>
                <div className="flex gap-1">
                  {onEditTask && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      onClick={(event) => onEditTask(template, task, event.currentTarget)}
                      aria-label={`Edit task “${task.title}”`}
                    >
                      <PenLine aria-hidden />
                    </Button>
                  )}
                  {onRemoveTask && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      onClick={(event) => onRemoveTask(template, task, event.currentTarget)}
                      aria-label={`Remove task “${task.title}”`}
                    >
                      <Trash2 aria-hidden />
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ol>
        )}

        {onAddTask && (
          <footer className="mt-auto flex justify-end border-t border-grout pt-4">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={(event) => onAddTask(template, event.currentTarget)}
              aria-label={`Add a task to “${template.name}”`}
            >
              <Plus aria-hidden />
              Add task
            </Button>
          </footer>
        )}
      </article>
    </Tile>
  );
}
