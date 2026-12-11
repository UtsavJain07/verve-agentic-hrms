import { Skeleton } from "@/components/ui/skeleton";

/** The attendance page as shimmering outlines of the same size: the clock card, the month, then the records. */
export function AttendanceSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-grout">
      <span className="sr-only">Loading your attendance</span>
      <div className="grid gap-grout lg:grid-cols-5">
        <Skeleton className="h-[30rem] rounded-card lg:col-span-2" />
        <Skeleton className="h-[30rem] rounded-card lg:col-span-3" />
      </div>
      <Skeleton className="h-96 rounded-card" />
    </div>
  );
}
