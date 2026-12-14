import { Skeleton } from "@/components/ui/skeleton";

/** The question box and its suggestions as outlines, while the conversation's code arrives. */
export function AskSkeleton({ compact = false }: { compact?: boolean }) {
  return (
    <div role="status" className="flex flex-col gap-4">
      <span className="sr-only">Loading the question box</span>
      <Skeleton className={compact ? "h-32 rounded-card" : "h-36 rounded-card"} />
      <Skeleton className="h-5 w-48" />
      <div className="flex flex-wrap gap-2">
        {Array.from({ length: 3 }, (_, index) => (
          <Skeleton key={index} className="h-8 w-56 rounded-chip" />
        ))}
      </div>
    </div>
  );
}
