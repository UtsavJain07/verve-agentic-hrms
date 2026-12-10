import { Skeleton } from "@/components/ui/skeleton";

/** The chart's frame with a few shimmering cards, the shape of what is coming. */
export function OrgSkeleton() {
  return (
    <div role="status" className="relative h-[calc(100dvh-15rem)] min-h-[30rem] overflow-hidden rounded-card border border-grout bg-surface-1">
      <span className="sr-only">Loading the org chart</span>
      <div className="flex h-full flex-col items-center gap-16 pt-16">
        <Skeleton className="h-20 w-60" />
        <div className="flex gap-6">
          <Skeleton className="h-20 w-60" />
          <Skeleton className="h-20 w-60 max-md:hidden" />
          <Skeleton className="h-20 w-60 max-lg:hidden" />
        </div>
      </div>
    </div>
  );
}
