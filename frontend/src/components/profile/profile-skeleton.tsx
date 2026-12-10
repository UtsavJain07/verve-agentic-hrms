import { Skeleton } from "@/components/ui/skeleton";

/** One section of a profile as shimmering outlines while its data loads. */
export function PanelSkeleton() {
  return (
    <div role="status" className="grid gap-grout lg:grid-cols-2">
      <span className="sr-only">Loading this section</span>
      <Skeleton className="h-64 rounded-card" />
      <Skeleton className="h-64 rounded-card" />
    </div>
  );
}

/** A whole profile as shimmering outlines, the same shape as the real one. */
export function ProfileSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-8">
      <span className="sr-only">Loading the profile</span>
      <div className="glaze flex flex-col gap-6 rounded-card border border-grout p-6 sm:flex-row sm:p-8">
        <Skeleton className="size-24 shrink-0 rounded-card" />
        <div className="flex flex-1 flex-col gap-3">
          <Skeleton className="h-4 w-20" />
          <Skeleton className="h-10 w-72 max-w-full" />
          <Skeleton className="h-6 w-56 max-w-full" />
          <Skeleton className="h-6 w-80 max-w-full" />
        </div>
      </div>
      <div className="flex gap-2 border-b border-grout pb-3">
        {Array.from({ length: 4 }, (_, index) => (
          <Skeleton key={index} className="h-7 w-24" />
        ))}
      </div>
      <div className="grid gap-grout lg:grid-cols-2">
        <Skeleton className="h-64 rounded-card" />
        <Skeleton className="h-64 rounded-card" />
      </div>
    </div>
  );
}
