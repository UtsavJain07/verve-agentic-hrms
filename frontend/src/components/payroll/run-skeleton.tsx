import { Skeleton } from "@/components/ui/skeleton";

/** A run as outlines of the same size: the header with its stepper, the actions, the totals and the charts. */
export function RunSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-8">
      <span className="sr-only">Loading the run</span>
      <Skeleton className="h-60 rounded-card" />
      <div className="flex flex-wrap gap-3">
        <Skeleton className="h-10 w-36" />
        <Skeleton className="h-10 w-28" />
      </div>
      <div className="grid grid-cols-2 gap-grout md:grid-cols-5">
        {Array.from({ length: 5 }, (_, index) => (
          <Skeleton key={index} className="h-24" />
        ))}
      </div>
      <Skeleton className="h-96 rounded-card" />
    </div>
  );
}
