import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

import { COMPONENT_ORDER, TILE_SPAN } from "./status-display";

/*
 * Outlines that hold the space of the live status board while it loads, and
 * of its check tiles until the first answer, so little moves when it arrives.
 */

/** The check tiles, until the first answer arrives. */
export function ChecksSkeleton() {
  return (
    <div className="grid gap-grout sm:grid-cols-2 lg:grid-cols-6">
      {COMPONENT_ORDER.map((id) => (
        <Skeleton key={id} className={cn("h-56 rounded-card", TILE_SPAN[id])} />
      ))}
    </div>
  );
}

/** The whole status board. */
export function StatusBoardSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-12">
      <span className="sr-only">Loading system status</span>
      <Skeleton className="h-40 rounded-card" />
      <div className="flex flex-col gap-5">
        <Skeleton className="h-12 w-72 max-w-full" />
        <ChecksSkeleton />
      </div>
      <div className="flex flex-col gap-5">
        <Skeleton className="h-12 w-72 max-w-full" />
        <div className="grid gap-grout md:grid-cols-2">
          <Skeleton className="h-72 rounded-card" />
          <Skeleton className="h-72 rounded-card" />
        </div>
      </div>
    </div>
  );
}
