import { Skeleton } from "@/components/ui/skeleton";

/** The goals view as outlines of the same size: the filter bar, then two rows of cards. */
export function GoalsSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-6">
      <span className="sr-only">Loading goals</span>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-wrap gap-4">
          <Skeleton className="h-11 w-72" />
          <Skeleton className="h-16 w-56" />
        </div>
        <Skeleton className="h-10 w-36" />
      </div>
      <div className="grid gap-grout lg:grid-cols-2">
        {Array.from({ length: 4 }, (_, index) => (
          <Skeleton key={index} className="h-80 rounded-card" />
        ))}
      </div>
    </div>
  );
}

/** The reviews view as outlines: the cycle bar, the viewer's review, then the ones to write. */
export function ReviewsSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-8">
      <span className="sr-only">Loading reviews</span>
      <Skeleton className="h-16 w-56" />
      <div className="flex flex-col gap-4">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-12 rounded-tile" />
        <Skeleton className="h-24 rounded-tile" />
        <Skeleton className="h-44 rounded-tile" />
      </div>
      <div className="flex flex-col gap-grout">
        <Skeleton className="h-8 w-48" />
        {Array.from({ length: 3 }, (_, index) => (
          <Skeleton key={index} className="h-20 rounded-card" />
        ))}
      </div>
    </div>
  );
}

/** The 9-box as outlines: the filters, the three-by-three grid, then the unplaced tray. */
export function NineBoxSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-6">
      <span className="sr-only">Loading the 9-box</span>
      <div className="flex flex-wrap gap-4">
        <Skeleton className="h-16 w-56" />
        <Skeleton className="h-16 w-56" />
      </div>
      <div className="grid gap-grout sm:grid-cols-3">
        {Array.from({ length: 9 }, (_, index) => (
          <Skeleton key={index} className="h-36 rounded-card" />
        ))}
      </div>
      <Skeleton className="h-28 rounded-card" />
    </div>
  );
}
