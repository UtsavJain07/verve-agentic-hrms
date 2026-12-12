import { Skeleton } from "@/components/ui/skeleton";

/** A payslip as outlines of the same size: the heading, the person, the net pay with its donut, and the line tables. */
export function PayslipSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-6">
      <span className="sr-only">Loading the payslip</span>
      <Skeleton className="h-16 w-72 max-w-full" />
      <Skeleton className="h-24" />
      <Skeleton className="h-64" />
      <div className="grid gap-4 sm:grid-cols-2">
        <Skeleton className="h-56" />
        <Skeleton className="h-56" />
      </div>
    </div>
  );
}
