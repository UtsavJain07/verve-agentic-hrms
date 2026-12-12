import { Skeleton } from "@/components/ui/skeleton";

/** The feed as outlines of the same size: the pinned post, then two more. */
export function AnnouncementsSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-grout">
      <span className="sr-only">Loading announcements</span>
      <Skeleton className="h-72 rounded-card" />
      <Skeleton className="h-56 rounded-card" />
      <Skeleton className="h-56 rounded-card" />
    </div>
  );
}
