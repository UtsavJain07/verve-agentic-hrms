import { Skeleton } from "@/components/ui/skeleton";

/** The viewer's open tasks as outlines: a heading and a few rows. */
export function MyTasksSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-4">
      <span className="sr-only">Loading your tasks</span>
      <Skeleton className="h-7 w-32" />
      <div className="flex flex-col gap-px overflow-hidden rounded-card">
        {Array.from({ length: 3 }, (_, index) => (
          <Skeleton key={index} className="h-14 rounded-none" />
        ))}
      </div>
    </div>
  );
}

/** The board's checklists as outlines: two rows of tiles. */
export function ChecklistTilesSkeleton() {
  return (
    <div role="status" className="grid gap-grout sm:grid-cols-2 xl:grid-cols-3">
      <span className="sr-only">Loading the checklists</span>
      {Array.from({ length: 6 }, (_, index) => (
        <Skeleton key={index} className="h-60 rounded-card" />
      ))}
    </div>
  );
}

/** The onboarding board as outlines of the same shape: my tasks, the filters, then the tiles. */
export function BoardSkeleton() {
  return (
    <div className="flex flex-col gap-10">
      <MyTasksSkeleton />
      <div className="flex flex-col gap-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <Skeleton className="h-7 w-36" />
          <div className="flex flex-wrap gap-4">
            <Skeleton className="h-11 w-80" />
            <Skeleton className="h-16 w-48" />
          </div>
        </div>
        <ChecklistTilesSkeleton />
      </div>
    </div>
  );
}

/** A checklist as outlines: the header, then a group of tasks per owner. */
export function ChecklistSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-8">
      <span className="sr-only">Loading the checklist</span>
      <Skeleton className="h-40 rounded-card" />
      {Array.from({ length: 3 }, (_, index) => (
        <div key={index} className="flex flex-col gap-3">
          <Skeleton className="h-7 w-40" />
          <Skeleton className="h-36 rounded-card" />
        </div>
      ))}
    </div>
  );
}

/** The template editor as outlines: a section per kind with its cards. */
export function TemplatesSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-10">
      <span className="sr-only">Loading the templates</span>
      {Array.from({ length: 2 }, (_, section) => (
        <div key={section} className="flex flex-col gap-4">
          <div className="flex items-end justify-between gap-4">
            <Skeleton className="h-7 w-48" />
            <Skeleton className="h-10 w-36" />
          </div>
          <div className="grid gap-grout lg:grid-cols-2">
            <Skeleton className="h-72 rounded-card" />
            <Skeleton className="h-72 rounded-card" />
          </div>
        </div>
      ))}
    </div>
  );
}
