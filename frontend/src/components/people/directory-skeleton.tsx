import { Skeleton } from "@/components/ui/skeleton";

/** The directory as shimmering outlines: the filter row, then rows of people. */
export function DirectorySkeleton() {
  return (
    <div role="status" className="flex flex-col gap-5">
      <span className="sr-only">Loading the directory</span>
      <div className="flex flex-wrap items-end gap-3">
        <Skeleton className="h-10 w-full max-w-sm" />
        <Skeleton className="h-10 w-40" />
        <Skeleton className="h-10 w-40" />
        <Skeleton className="h-10 w-36" />
        <Skeleton className="ml-auto h-10 w-24" />
      </div>
      <div className="flex flex-col gap-1.5">
        {Array.from({ length: 9 }, (_, index) => (
          <Skeleton key={index} className="h-14" />
        ))}
      </div>
    </div>
  );
}
