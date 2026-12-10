import { Skeleton } from "@/components/ui/skeleton";

/** The department cards as shimmering outlines, the same size as the real ones. */
export function DepartmentsSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-6">
      <span className="sr-only">Loading departments</span>
      <Skeleton className="-mt-4 h-7 w-[26rem] max-w-full" />
      <div className="grid gap-grout sm:grid-cols-2 xl:grid-cols-3">
        {Array.from({ length: 6 }, (_, index) => (
          <Skeleton key={index} className="h-80 rounded-card" />
        ))}
      </div>
    </div>
  );
}
