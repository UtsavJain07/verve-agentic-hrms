import { Skeleton } from "@/components/ui/skeleton";

/** The fairness page's shape while its code and data load. */
export function FairnessSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-8">
      <span className="sr-only">Loading the fairness audit</span>
      <Skeleton className="h-52 rounded-card" />
      <Skeleton className="h-96" />
    </div>
  );
}
