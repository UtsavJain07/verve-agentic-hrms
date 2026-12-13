"use client";

import Link from "next/link";
import { CalendarDays } from "lucide-react";

import { RingGauge } from "@/components/verve/ring-gauge";
import { Tile } from "@/components/verve/tile";
import { TileAvatar } from "@/components/verve/tile-avatar";
import { anchorText, dueText, progressText } from "@/lib/onboarding/progress";
import type { ChecklistCardView } from "@/lib/onboarding/types";

import { ChecklistKindBadge, ChecklistStatusBadge, OverdueBadge } from "./badges";

export interface ChecklistTileProps {
  checklist: ChecklistCardView;
  /** "YYYY-MM-DD" from the API's clock. */
  today: string;
  /** The tile's place on the board, so the rings fill one after another. */
  index?: number;
}

/**
 * A checklist on the board: whose it is, a ring of the tasks closed, the
 * joining or last working day, how many tasks are overdue, and the task due
 * next. The person's name links to the checklist, over the whole tile.
 */
export function ChecklistTile({ checklist, today, index = 0 }: ChecklistTileProps) {
  const { person, done, total, overdue, nextTask } = checklist;
  const headingId = `checklist-${checklist.id}`;
  const detail = [person.title, person.department].filter(Boolean).join(" · ");
  const accent = overdue > 0 ? "marigold" : checklist.status === "completed" ? "jade" : undefined;

  return (
    <Tile tilt={false} accent={accent} className="h-full" data-testid="checklist-tile" data-checklist-id={checklist.id}>
      <article aria-labelledby={headingId} className="flex h-full flex-col gap-5">
        <header className="flex items-start gap-3">
          <TileAvatar name={person.name} color={person.tileColor} size="md" />
          <div className="flex min-w-0 flex-1 flex-col">
            <h3 id={headingId} className="truncate text-lg text-fg">
              <Link
                href={`/app/onboarding/${checklist.id}`}
                className="rounded-tile after:absolute after:inset-0 after:rounded-card hover:text-terracotta"
              >
                {person.name}
              </Link>
            </h3>
            {detail && <p className="truncate text-sm text-fg-muted">{detail}</p>}
          </div>
          <ChecklistKindBadge kind={checklist.kind} />
        </header>

        <div className="flex items-center gap-4">
          <RingGauge value={done} max={Math.max(total, 1)} size="sm" tone={checklist.status === "completed" ? "jade" : "terracotta"} order={index}>
            <span aria-hidden className="font-sans text-md font-semibold text-fg tabular-nums">
              {done}/{total}
            </span>
          </RingGauge>
          <div className="flex min-w-0 flex-col items-start gap-1.5 text-sm">
            <p className="text-fg" data-testid="checklist-progress">
              {progressText(done, total)}
            </p>
            <p className="flex items-center gap-1.5 text-fg-muted">
              <CalendarDays aria-hidden className="size-3.5 shrink-0" />
              {anchorText(checklist.kind, checklist.anchorDate, today)}
            </p>
            {checklist.status !== "active" && <ChecklistStatusBadge status={checklist.status} />}
            {overdue > 0 && <OverdueBadge count={overdue} />}
          </div>
        </div>

        <footer className="mt-auto border-t border-grout pt-3 text-sm" data-testid="next-task">
          {nextTask ? (
            <p className="flex min-w-0 flex-col gap-0.5">
              <span className="text-xs text-fg-muted">Next task</span>
              <span className="truncate text-fg">{nextTask.title}</span>
              <span className="text-fg-muted">{dueText(nextTask.dueOn, today)}</span>
            </p>
          ) : (
            <p className="text-fg-muted">{checklist.status === "cancelled" ? "Stopped before every task was closed." : "Every task is closed."}</p>
          )}
        </footer>
      </article>
    </Tile>
  );
}
