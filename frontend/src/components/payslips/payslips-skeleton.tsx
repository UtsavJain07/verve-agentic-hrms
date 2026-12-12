import { Skeleton } from "@/components/ui/skeleton";

/** The payslips page as outlines of the same size: the latest month with its donut, then a card per month. */
export function PayslipsSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-10">
      <span className="sr-only">Loading the payslips</span>
      <Skeleton className="h-80 rounded-card" />
      <div className="flex flex-col gap-3">
        <Skeleton className="h-7 w-56" />
        <div className="grid gap-grout sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }, (_, index) => (
            <Skeleton key={index} className="h-40 rounded-card" />
          ))}
        </div>
      </div>
    </div>
  );
}
