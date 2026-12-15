"use client";

import { useState } from "react";
import Link from "next/link";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { LoaderCircle, Settings2 } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { useViewer } from "@/components/session/viewer-provider";
import { Button } from "@/components/ui/button";
import { editsTemplates } from "@/lib/onboarding/access";
import { DEFAULT_BOARD_FILTERS, emptyBoardText, type BoardFilters } from "@/lib/onboarding/board";
import { useOfficeToday } from "@/lib/onboarding/clock";
import { checklistsOf, checklistsOptions, myTasksOptions } from "@/lib/onboarding/queries";

import { BoardFiltersBar } from "./board-filters";
import { ChecklistBoard } from "./checklist-board";
import { MyTasks } from "./my-tasks";
import { BoardSkeleton, ChecklistTilesSkeleton } from "./onboarding-skeletons";

/** The onboarding board: the viewer's open tasks first, then a tile per checklist they may see. */
export function OnboardingBoard() {
  const today = useOfficeToday();
  if (today === null) {
    return <BoardSkeleton />;
  }
  return <BoardFor today={today} />;
}

function BoardFor({ today }: { today: string }) {
  const viewer = useViewer();
  const [filters, setFilters] = useState<BoardFilters>(DEFAULT_BOARD_FILTERS);
  const myTasks = useQuery(myTasksOptions());
  const checklists = useInfiniteQuery(checklistsOptions(filters));

  // The checklists sit below the viewer's tasks, and nobody knows how many tasks there are until
  // they arrive. Drawn earlier, the whole section would jump when the list settled, so the board
  // keeps its skeleton until then (both reads are already on their way).
  if (myTasks.isPending) {
    return <BoardSkeleton />;
  }

  return (
    <div className="flex flex-col gap-10">
      {myTasks.isError ? (
        <InlineProblem error={myTasks.error} onRetry={() => void myTasks.refetch()} />
      ) : (
        <MyTasks tasks={myTasks.data} today={today} />
      )}

      <section aria-labelledby="checklists-heading" className="flex flex-col gap-6">
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div className="flex flex-col gap-1">
            <h2 id="checklists-heading" className="text-xl text-fg">
              Checklists
            </h2>
            {editsTemplates(viewer) && (
              <Link href="/app/onboarding/templates" className="flex w-fit items-center gap-1.5 rounded-tile text-sm text-fg-muted hover:text-fg">
                <Settings2 aria-hidden className="size-4" />
                Edit the templates checklists are made from
              </Link>
            )}
          </div>
          <BoardFiltersBar filters={filters} onChange={setFilters} />
        </header>

        {checklists.isPending ? (
          <ChecklistTilesSkeleton />
        ) : checklists.isError ? (
          <InlineProblem error={checklists.error} onRetry={() => void checklists.refetch()} />
        ) : (
          <div className={checklists.isPlaceholderData ? "opacity-60 transition-opacity duration-ui" : undefined} aria-busy={checklists.isPlaceholderData}>
            <ChecklistBoard checklists={checklistsOf(checklists.data)} today={today} emptyText={emptyBoardText(filters)} />
          </div>
        )}

        {checklists.hasNextPage && (
          <Button variant="secondary" className="self-center" disabled={checklists.isFetchingNextPage} onClick={() => void checklists.fetchNextPage()}>
            {checklists.isFetchingNextPage && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
            {checklists.isFetchingNextPage ? "Loading…" : "Show more checklists"}
          </Button>
        )}
      </section>
    </div>
  );
}
