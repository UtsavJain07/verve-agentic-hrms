import { Skeleton } from "@/components/ui/skeleton";

/** The library as outlines of the same size: the filters (unless they already show), then a grid of policy tiles. */
export function LibrarySkeleton({ withFilters = true }: { withFilters?: boolean }) {
  return (
    <div role="status" className="flex flex-col gap-6">
      <span className="sr-only">Loading the policies</span>
      {withFilters && (
        <div className="flex flex-wrap gap-4">
          <Skeleton className="h-16 w-full sm:w-72" />
          <Skeleton className="h-16 w-full sm:w-56" />
        </div>
      )}
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {Array.from({ length: 6 }, (_, index) => (
          <Skeleton key={index} className="h-52 rounded-card" />
        ))}
      </div>
    </div>
  );
}
