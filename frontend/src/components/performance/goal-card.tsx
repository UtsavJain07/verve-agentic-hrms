"use client";

import { CalendarRange, Flag, PenLine } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Tile } from "@/components/verve/tile";
import { TileAvatar } from "@/components/verve/tile-avatar";
import { formatDate } from "@/lib/people/dates";
import { formatPercent } from "@/lib/performance/progress";
import type { GoalView, KeyResultView } from "@/lib/performance/types";

import { KeyResultRow } from "./key-result-row";
import { OkrBar } from "./okr-bar";
import { GoalStatusBadge } from "./status-badges";

export interface GoalCardProps {
  goal: GoalView;
  /** Shows whose goal it is, for lists of other people's goals. */
  showOwner?: boolean;
  /** Opens the goal drawer; `trigger` takes focus back when it closes. */
  onEdit?: (goal: GoalView, trigger: HTMLElement) => void;
  /** Starts loading the goal drawer before it is needed (on hover or focus of "Edit goal"). */
  onPreloadEdit?: () => void;
  /** Records a key result's new value; settles once the API has answered. */
  onCheckIn?: (goal: GoalView, keyResult: KeyResultView, current: number) => Promise<unknown>;
  /** "YYYY-MM-DD", to point out an active goal past its due date. */
  today?: string;
  /** The card's place in its list, so the bars grow one after another. */
  index?: number;
  /** The level of the goal's title: 2 under the page's title, 3 inside a person's section. */
  headingLevel?: 2 | 3;
}

/**
 * A goal as an OKR card: its title and status, the cycle and due date, the
 * overall progress, and each key result with its own bar. The overall bar is
 * the mean of the key results' bars, so a check-in moves both.
 */
export function GoalCard({ goal, showOwner = false, onEdit, onPreloadEdit, onCheckIn, today, index = 0, headingLevel = 2 }: GoalCardProps) {
  // The API says who may edit a goal and check in on it: its owner, their managers, and HR.
  const canEdit = goal.canEdit;
  const Heading = headingLevel === 3 ? "h3" : "h2";
  const headingId = `goal-${goal.id}`;
  const overdue = goal.status === "active" && goal.dueOn !== null && today !== undefined && goal.dueOn < today;
  const checkIn = canEdit && goal.status === "active" && onCheckIn ? (keyResult: KeyResultView, current: number) => onCheckIn(goal, keyResult, current) : undefined;

  return (
    <Tile tilt={false} accent={goal.status === "done" ? "jade" : undefined} className="h-full" data-testid="goal-card" data-goal-id={goal.id}>
      <article aria-labelledby={headingId} className="flex h-full flex-col gap-5">
        {showOwner && (
          <p className="flex items-center gap-2.5">
            <TileAvatar name={goal.owner.name} color={goal.owner.tileColor} size="sm" />
            <span className="flex min-w-0 flex-col">
              <span className="truncate text-md text-fg">{goal.owner.name}</span>
              {goal.owner.title && <span className="truncate text-xs text-fg-muted">{goal.owner.title}</span>}
            </span>
          </p>
        )}

        <header className="flex flex-col gap-2">
          <div className="flex items-start justify-between gap-3">
            <Heading id={headingId} className="min-w-0 text-lg break-words text-fg">
              {goal.title}
            </Heading>
            <GoalStatusBadge status={goal.status} />
          </div>
          <p className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-fg-muted">
            <span className="flex items-center gap-1.5">
              <CalendarRange aria-hidden className="size-3.5" />
              {goal.cycleName ?? "No review cycle"}
            </span>
            {goal.dueOn && (
              <span className="flex items-center gap-1.5">
                <Flag aria-hidden className={overdue ? "size-3.5 text-marigold" : "size-3.5"} />
                Due {formatDate(goal.dueOn)}
                {overdue && <span className="text-fg">(overdue)</span>}
              </span>
            )}
          </p>
        </header>

        <div className="flex flex-col gap-2">
          <p className="flex items-baseline justify-between gap-3">
            <span className="text-sm text-fg-muted">Progress</span>
            <span className="font-sans text-2xl font-semibold tracking-tight text-fg tabular-nums" data-testid="goal-progress">
              {formatPercent(goal.progress)}
            </span>
          </p>
          <OkrBar value={goal.progress} stagger={index} />
        </div>

        {goal.description && <p className="line-clamp-3 text-md whitespace-pre-line text-fg-muted">{goal.description}</p>}

        {goal.keyResults.length === 0 ? (
          <p className="rounded-tile border border-dashed border-grout-strong px-3 py-2.5 text-sm text-fg-muted">
            No key results yet. {canEdit ? "Add one to measure this goal." : "Progress shows once it has some."}
          </p>
        ) : (
          <ul aria-label={`Key results of “${goal.title}”`} className="flex flex-col gap-4">
            {goal.keyResults.map((keyResult, position) => (
              <KeyResultRow key={keyResult.id} keyResult={keyResult} onCheckIn={checkIn} stagger={index + position + 1} />
            ))}
          </ul>
        )}

        {canEdit && onEdit && (
          <footer className="mt-auto flex justify-end border-t border-grout pt-4">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={(event) => onEdit(goal, event.currentTarget)}
              onPointerEnter={onPreloadEdit}
              onFocus={onPreloadEdit}
              aria-label={`Edit goal “${goal.title}”`}
            >
              <PenLine aria-hidden />
              Edit goal
            </Button>
          </footer>
        )}
      </article>
    </Tile>
  );
}
