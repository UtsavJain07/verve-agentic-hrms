import { Skeleton } from "@/components/ui/skeleton";

/** The approvals page as outlines of the same size: the tabs, the keys, the card stack and the queue. */
export function ApprovalsSkeleton({ withTabs = true }: { withTabs?: boolean }) {
  return (
    <div role="status" className="flex flex-col gap-5">
      <span className="sr-only">Loading your approvals</span>
      {withTabs && <Skeleton className="h-11 w-72" />}
      <Skeleton className="h-6 w-80 max-w-full" />
      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_22rem] lg:items-start">
        <Skeleton className="h-[40rem] rounded-card" />
        <div className="flex flex-col gap-3">
          <Skeleton className="h-8 w-48" />
          {Array.from({ length: 3 }, (_, index) => (
            <Skeleton key={index} className="h-20" />
          ))}
          <Skeleton className="h-10" />
        </div>
      </div>
    </div>
  );
}
