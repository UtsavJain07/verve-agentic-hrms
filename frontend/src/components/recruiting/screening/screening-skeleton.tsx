import { Skeleton } from "@/components/ui/skeleton";

/** The screening page's shape while its code and data load. */
export function ScreeningSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-6">
      <span className="sr-only">Loading the screening</span>
      <Skeleton className="h-44 rounded-card" />
      <div className="flex flex-col gap-2">
        <Skeleton className="h-7 w-48" />
        {Array.from({ length: 5 }, (_, index) => (
          <Skeleton key={index} className="h-16" />
        ))}
      </div>
    </div>
  );
}
