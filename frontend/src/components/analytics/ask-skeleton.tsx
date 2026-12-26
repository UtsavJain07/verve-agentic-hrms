import { Skeleton } from "@/components/ui/skeleton";

/** Ask your data as outlines while its code arrives: the heading, the question box and the examples. */
export function AskSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-4">
      <span className="sr-only">Loading the question box</span>
      <Skeleton className="h-7 w-44" />
      <Skeleton className="h-5 w-full max-w-prose" />
      <Skeleton className="h-32 rounded-card" />
      <div className="flex flex-wrap gap-2">
        {Array.from({ length: 4 }, (_, index) => (
          <Skeleton key={index} className="h-8 w-52 rounded-chip" />
        ))}
      </div>
    </div>
  );
}
