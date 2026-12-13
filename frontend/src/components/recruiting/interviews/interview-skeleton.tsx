import { Skeleton } from "@/components/ui/skeleton";

/** An interview as outlines of the same size: the summary, then the scorecards beside the panel and the candidate. */
export function InterviewSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-8">
      <span className="sr-only">Loading the interview</span>
      <Skeleton className="h-44" />
      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <Skeleton className="h-96" />
        <div className="flex flex-col gap-8">
          <Skeleton className="h-40" />
          <Skeleton className="h-48" />
        </div>
      </div>
    </div>
  );
}
