import { Skeleton } from "@/components/ui/skeleton";

/** The team calendar as outlines of the same size. */
export function TeamCalendarSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-grout">
      <span className="sr-only">Loading the team calendar</span>
      <Skeleton className="h-10 w-72 max-w-full" />
      <Skeleton className="h-[28rem] rounded-card" />
      <Skeleton className="h-8 w-96 max-w-full" />
    </div>
  );
}
