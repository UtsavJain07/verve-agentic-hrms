import { Skeleton } from "@/components/ui/skeleton";

/** The Vera page's shape while its code loads: the conversations on the left, the conversation and its box on the right. */
export function VeraSkeleton() {
  return (
    <div data-testid="vera-skeleton" className="grid gap-8 lg:grid-cols-[18rem_minmax(0,1fr)]">
      <div className="order-last flex flex-col gap-3 lg:order-first">
        <div className="flex h-8 items-center justify-between gap-3">
          <Skeleton className="h-3 w-28" />
          <Skeleton className="h-8 w-40" />
        </div>
        {[0, 1, 2].map((row) => (
          <Skeleton key={row} className="h-14" />
        ))}
      </div>
      <div className="flex min-h-[28rem] flex-col gap-6">
        <Skeleton className="h-7 w-2/3" />
        <Skeleton className="h-24" />
        <div className="mt-auto flex flex-col gap-2">
          <Skeleton className="h-[4.75rem] rounded-card" />
          <Skeleton className="h-3 w-56" />
        </div>
      </div>
    </div>
  );
}
