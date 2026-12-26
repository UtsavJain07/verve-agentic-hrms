import { Skeleton } from "@/components/ui/skeleton";

/** The scorecard's shape while the server reads it. */
export function ScorecardSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-8">
      <span className="sr-only">Loading the scorecard</span>
      <div className="flex flex-col gap-3">
        <Skeleton className="h-4 w-32" />
        <Skeleton className="h-9 w-72" />
      </div>
      <Skeleton className="h-32 rounded-card" />
      <div className="grid gap-8 lg:grid-cols-2">
        <div className="flex flex-col gap-4">
          <Skeleton className="h-40" />
          <Skeleton className="h-40" />
          <Skeleton className="h-40" />
        </div>
        <Skeleton className="h-[28rem]" />
      </div>
    </div>
  );
}
