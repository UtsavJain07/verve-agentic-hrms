import { Skeleton } from "@/components/ui/skeleton";

/** A policy's page as outlines of the same size: its header and badges, then lines of text. */
export function ViewerSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-6">
      <span className="sr-only">Loading the policy</span>
      <div className="flex flex-wrap gap-2">
        <Skeleton className="h-6 w-44 rounded-chip" />
        <Skeleton className="h-6 w-36 rounded-chip" />
        <Skeleton className="h-6 w-28 rounded-chip" />
      </div>
      <div className="flex flex-wrap gap-3">
        <Skeleton className="h-10 w-48" />
        <Skeleton className="h-10 w-56" />
      </div>
      <div className="flex flex-col gap-3 rounded-card p-5">
        {Array.from({ length: 9 }, (_, index) => (
          <Skeleton key={index} className={index % 4 === 0 ? "h-7 w-1/3" : "h-4 w-full"} />
        ))}
      </div>
    </div>
  );
}
