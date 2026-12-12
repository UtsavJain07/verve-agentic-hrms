import { Skeleton } from "@/components/ui/skeleton";

/** The runs page as outlines of the same size: the bar with "New run", then a card per run. */
export function RunsSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-6">
      <span className="sr-only">Loading the payroll runs</span>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Skeleton className="h-6 w-64 max-w-full" />
        <Skeleton className="h-10 w-32" />
      </div>
      <div className="grid gap-grout md:grid-cols-2 xl:grid-cols-3">
        {Array.from({ length: 6 }, (_, index) => (
          <Skeleton key={index} className="h-56 rounded-card" />
        ))}
      </div>
    </div>
  );
}
