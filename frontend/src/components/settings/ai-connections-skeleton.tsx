import { Skeleton } from "@/components/ui/skeleton";

/** The tokens, the connection card and the snippets, in shape, while the server reads them. */
export function AiConnectionsSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-8">
      <span className="sr-only">Loading your AI connections</span>
      <div className="flex flex-col gap-3">
        <div className="flex items-end justify-between gap-3">
          <Skeleton className="h-7 w-48" />
          <Skeleton className="h-10 w-36" />
        </div>
        <Skeleton className="h-24" />
        <Skeleton className="h-24" />
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <Skeleton className="h-56" />
        <Skeleton className="h-56" />
      </div>
      <Skeleton className="h-40" />
    </div>
  );
}
