import { Skeleton } from "@/components/ui/skeleton";

/** The jobs page as outlines of the same size: the filters, then a grid of job cards. */
export function JobsSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-6">
      <span className="sr-only">Loading the jobs</span>
      <div className="flex flex-wrap gap-4">
        <Skeleton className="h-16 w-full sm:w-56" />
        <Skeleton className="h-16 w-full sm:w-56" />
      </div>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {Array.from({ length: 6 }, (_, index) => (
          <Skeleton key={index} className="h-60 rounded-card" />
        ))}
      </div>
    </div>
  );
}
