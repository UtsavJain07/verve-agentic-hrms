"use client";

import { CalendarDays, CircleCheck } from "lucide-react";

import { RingGauge } from "@/components/verve/ring-gauge";
import { TileAvatar } from "@/components/verve/tile-avatar";
import { anchorText, formatOfficeDay, progressText } from "@/lib/onboarding/progress";
import type { ChecklistView } from "@/lib/onboarding/types";

import { ChecklistKindBadge, ChecklistStatusBadge, OverdueBadge } from "./badges";

/**
 * The top of a checklist page: whose checklist it is, its kind and status,
 * the joining or last working day, and a ring of the tasks closed so far.
 */
export function ChecklistHeader({ checklist, today }: { checklist: ChecklistView; today: string }) {
  const { person, done, total, overdue } = checklist;
  const detail = [person.title, person.department].filter(Boolean).join(" · ");

  return (
    <section
      aria-labelledby="checklist-person"
      className="glaze flex flex-col gap-6 rounded-card p-6 sm:flex-row sm:items-center sm:justify-between"
      data-testid="checklist-header"
    >
      <div className="flex min-w-0 items-center gap-4">
        <TileAvatar name={person.name} color={person.tileColor} size="lg" />
        <div className="flex min-w-0 flex-col gap-1.5">
          <div className="flex flex-wrap gap-2">
            <ChecklistKindBadge kind={checklist.kind} />
            <ChecklistStatusBadge status={checklist.status} />
          </div>
          <h2 id="checklist-person" className="text-2xl break-words text-fg">
            {person.name}
          </h2>
          {detail && <p className="text-md text-fg-muted">{detail}</p>}
          <p className="flex items-center gap-1.5 text-sm text-fg-muted">
            <CalendarDays aria-hidden className="size-3.5 shrink-0" />
            {anchorText(checklist.kind, checklist.anchorDate, today)}
          </p>
        </div>
      </div>

      <div className="flex items-center gap-4">
        <RingGauge value={done} max={Math.max(total, 1)} size="md" tone={checklist.status === "completed" ? "jade" : "terracotta"}>
          <span aria-hidden className="font-sans text-2xl font-semibold text-fg tabular-nums">
            {done}/{total}
          </span>
        </RingGauge>
        <div className="flex flex-col items-start gap-2 text-sm">
          <p className="text-md text-fg" data-testid="checklist-progress">
            {progressText(done, total)}
          </p>
          {overdue > 0 && <OverdueBadge count={overdue} />}
          {checklist.completedAt && (
            <p className="flex items-center gap-1.5 text-fg-muted">
              <CircleCheck aria-hidden className="size-3.5 text-jade" />
              Completed on {formatOfficeDay(checklist.completedAt)}
            </p>
          )}
          {checklist.status === "cancelled" && <p className="max-w-56 text-fg-muted">Stopped early: its tasks stay as they were, for the record.</p>}
        </div>
      </div>
    </section>
  );
}
