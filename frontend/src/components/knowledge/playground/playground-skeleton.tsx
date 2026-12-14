import { Skeleton } from "@/components/ui/skeleton";

/** The query box as an outline, while the playground's code arrives. */
export function PlaygroundSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-4">
      <span className="sr-only">Loading the search playground</span>
      <Skeleton className="h-5 w-40" />
      <div className="flex gap-2">
        <Skeleton className="h-10 flex-1" />
        <Skeleton className="h-10 w-28" />
      </div>
    </div>
  );
}

/** The results as outlines: the check, then four columns of passages. */
export function ResultsSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-8">
      <span className="sr-only">Searching</span>
      <Skeleton className="h-40 rounded-card" />
      <div className="grid gap-grout md:grid-cols-2 xl:grid-cols-4">
        {Array.from({ length: 4 }, (_, column) => (
          <div key={column} className="flex flex-col gap-2">
            <Skeleton className="h-6 w-24" />
            {Array.from({ length: 4 }, (_, row) => (
              <Skeleton key={row} className="h-24" />
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}
