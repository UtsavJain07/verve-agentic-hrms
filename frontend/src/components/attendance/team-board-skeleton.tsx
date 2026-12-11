import { Skeleton } from "@/components/ui/skeleton";

/** The team board as outlines of the same size: the day's totals, then one row per person. */
export function TeamBoardSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-grout">
      <span className="sr-only">Loading the team board</span>
      <Skeleton className="h-12 w-80 max-w-full" />
      <div className="grid gap-grout sm:grid-cols-2 lg:grid-cols-4">
        {Array.from({ length: 4 }, (_, index) => (
          <Skeleton key={index} className="h-24 rounded-card" />
        ))}
      </div>
      <Skeleton className="h-96 rounded-card" />
    </div>
  );
}
