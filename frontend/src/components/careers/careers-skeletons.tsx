import { Skeleton } from "@/components/ui/skeleton";

/*
 * Outlines that hold the place of the careers pages' parts while they load,
 * each the size of what replaces it, so little moves when it arrives.
 */

/** The open jobs: the line about the company, then two rows of cards. */
export function JobsSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-8">
      <span className="sr-only">Loading the open jobs</span>
      <Skeleton className="h-7 w-80 max-w-full" />
      <div className="grid gap-grout md:grid-cols-2">
        {Array.from({ length: 4 }, (_, index) => (
          <Skeleton key={index} className="h-60 rounded-card" />
        ))}
      </div>
    </div>
  );
}

/** A job's page: its title, facts and description. */
export function JobSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-8">
      <span className="sr-only">Loading the job</span>
      <div className="flex flex-col gap-4">
        <Skeleton className="h-4 w-28" />
        <Skeleton className="h-11 w-full max-w-lg" />
        <Skeleton className="h-5 w-full max-w-md" />
      </div>
      <div className="flex flex-col gap-3">
        <Skeleton className="h-7 w-40" />
        <Skeleton className="h-28 rounded-card" />
        <Skeleton className="h-40 rounded-card" />
      </div>
    </div>
  );
}

/** The application form, until its code has loaded. */
export function ApplyFormSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-4">
      <span className="sr-only">Loading the application form</span>
      <div className="grid gap-4 sm:grid-cols-2">
        {Array.from({ length: 4 }, (_, index) => (
          <Skeleton key={index} className="h-16" />
        ))}
      </div>
      <Skeleton className="h-20" />
      <Skeleton className="h-28" />
      <Skeleton className="h-14" />
      <Skeleton className="h-10 w-44" />
    </div>
  );
}
