"use client";

import { ClipboardList } from "lucide-react";

import type { ChecklistCardView } from "@/lib/onboarding/types";
import { cn } from "@/lib/utils";

import { ChecklistTile } from "./checklist-tile";

/** How many tiles rise in one after another; the rest appear at once. */
const STAGGERED = 12;

export interface ChecklistBoardProps {
  checklists: readonly ChecklistCardView[];
  today: string;
  /** What to say when the filters match nothing. */
  emptyText: string;
}

/** The board: a tile per checklist, as many columns as fit. */
export function ChecklistBoard({ checklists, today, emptyText }: ChecklistBoardProps) {
  if (checklists.length === 0) {
    return (
      <p
        className="flex flex-col items-center gap-3 rounded-card border border-dashed border-grout-strong px-4 py-10 text-center text-md text-fg-muted"
        data-testid="board-empty"
      >
        <ClipboardList aria-hidden className="size-6" strokeWidth={1.75} />
        {emptyText}
      </p>
    );
  }
  return (
    <ul aria-label="Checklists" className="grid gap-grout sm:grid-cols-2 xl:grid-cols-3">
      {checklists.map((checklist, index) => (
        <li key={checklist.id} className={cn(index < STAGGERED && "enter-tile")} style={index < STAGGERED ? { "--stagger": index } : undefined}>
          <ChecklistTile checklist={checklist} today={today} index={index} />
        </li>
      ))}
    </ul>
  );
}
