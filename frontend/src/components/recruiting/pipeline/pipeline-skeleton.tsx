import { Skeleton } from "@/components/ui/skeleton";

/** A job's board as outlines of the same size: the job above, then five columns of cards. */
export function PipelineSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-6">
      <span className="sr-only">Loading the pipeline</span>
      <Skeleton className="h-24 rounded-card" />
      <div className="flex gap-3 overflow-hidden">
        {Array.from({ length: 5 }, (_, index) => (
          <Skeleton key={index} className="h-96 w-[85%] shrink-0 rounded-card md:w-auto md:min-w-52 md:flex-1" />
        ))}
      </div>
    </div>
  );
}
