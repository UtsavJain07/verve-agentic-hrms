import { Skeleton } from "@/components/ui/skeleton";

/** The Command Center's tiles as shimmering outlines, the same size as the real ones. */
export function CommandCenterSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-8">
      <span className="sr-only">Loading the Command Center</span>
      <Skeleton className="-mt-6 h-7 w-96 max-w-full" />
      <div className="grid gap-grout sm:grid-cols-2 lg:grid-cols-4">
        {Array.from({ length: 4 }, (_, index) => (
          <Skeleton key={index} className="h-40 rounded-card" />
        ))}
      </div>
      <div className="flex flex-col gap-4">
        <Skeleton className="h-7 w-24" />
        <div className="grid gap-grout lg:grid-cols-3">
          {Array.from({ length: 3 }, (_, index) => (
            <Skeleton key={index} className="h-56 rounded-card" />
          ))}
        </div>
      </div>
      <Skeleton className="h-44 rounded-card" />
      <div className="grid gap-grout lg:grid-cols-5">
        <Skeleton className="h-96 rounded-card lg:col-span-3" />
        <Skeleton className="h-96 rounded-card lg:col-span-2" />
      </div>
      <Skeleton className="h-40 rounded-card" />
    </div>
  );
}
