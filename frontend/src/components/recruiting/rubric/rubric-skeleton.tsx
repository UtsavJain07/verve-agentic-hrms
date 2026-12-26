import { Skeleton } from "@/components/ui/skeleton";

/** The rubric's shape while its code and data load. */
export function RubricSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-4">
      <span className="sr-only">Loading the rubric</span>
      <Skeleton className="h-10 w-64" />
      <Skeleton className="h-28" />
      <Skeleton className="h-28" />
      <Skeleton className="h-28" />
    </div>
  );
}
