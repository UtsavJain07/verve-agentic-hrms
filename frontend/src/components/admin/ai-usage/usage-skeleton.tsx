import { Skeleton } from "@/components/ui/skeleton";

/** The card as outlines: the overview, then the model tiles. */
export function UsageSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-10">
      <span className="sr-only">Loading today&apos;s AI usage</span>
      <Skeleton className="h-36 rounded-card" />
      <div className="grid gap-grout md:grid-cols-2 xl:grid-cols-3">
        {Array.from({ length: 4 }, (_, index) => (
          <Skeleton key={index} className="h-[28rem] rounded-card" />
        ))}
      </div>
    </div>
  );
}
