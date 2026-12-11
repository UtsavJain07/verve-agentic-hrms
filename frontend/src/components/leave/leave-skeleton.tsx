import { Skeleton } from "@/components/ui/skeleton";

/** The leave page as outlines of the same size: the balances, the other types, then the requests. */
export function LeaveSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-8">
      <span className="sr-only">Loading your leave</span>
      <div className="flex flex-col gap-grout">
        <div className="flex items-end justify-between gap-4">
          <Skeleton className="h-8 w-40" />
          <Skeleton className="h-12 w-44" />
        </div>
        <div className="grid gap-grout sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 3 }, (_, index) => (
            <Skeleton key={index} className="h-44 rounded-card" />
          ))}
        </div>
        <Skeleton className="h-16 rounded-card" />
      </div>
      <Skeleton className="h-96 rounded-card" />
    </div>
  );
}
