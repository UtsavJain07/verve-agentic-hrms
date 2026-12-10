import { Skeleton } from "@/components/ui/skeleton";

/** An admin list as shimmering outlines: the filter row, then rows. `label` is what screen readers hear. */
export function TableSkeleton({ label, rows = 8 }: { label: string; rows?: number }) {
  return (
    <div role="status" className="flex flex-col gap-5">
      <span className="sr-only">{label}</span>
      <div className="flex flex-wrap items-end gap-3">
        <Skeleton className="h-10 w-full max-w-sm" />
        <Skeleton className="h-10 w-40" />
        <Skeleton className="h-10 w-40" />
      </div>
      <div className="flex flex-col gap-1.5">
        {Array.from({ length: rows }, (_, index) => (
          <Skeleton key={index} className="h-14" />
        ))}
      </div>
    </div>
  );
}
