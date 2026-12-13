import { Skeleton } from "@/components/ui/skeleton";

/** The interviews page as outlines of the same size: the two sections with a day of rows each. */
export function InterviewsSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-10">
      <span className="sr-only">Loading the interviews</span>
      {[0, 1].map((section) => (
        <div key={section} className="flex flex-col gap-4">
          <Skeleton className="h-7 w-40" />
          <Skeleton className="h-4 w-32" />
          <Skeleton className="h-16" />
          <Skeleton className="h-16" />
        </div>
      ))}
    </div>
  );
}
