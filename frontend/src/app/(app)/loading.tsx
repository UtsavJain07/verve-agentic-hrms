import { Skeleton } from "@/components/ui/skeleton";

/** Shown inside the shell while an app page loads: the page's tiles, as shimmering outlines. */
export default function AppLoading() {
  return (
    <div role="status" className="mx-auto flex max-w-6xl flex-col gap-8">
      <span className="sr-only">Loading</span>
      <div className="flex flex-col gap-3">
        <Skeleton className="h-4 w-32" />
        <Skeleton className="h-10 w-72 max-w-full" />
      </div>
      <div className="grid gap-grout md:grid-cols-3">
        <Skeleton className="h-56 rounded-card md:col-span-2" />
        <Skeleton className="h-56 rounded-card" />
        <Skeleton className="h-36 rounded-card" />
        <Skeleton className="h-36 rounded-card" />
        <Skeleton className="h-36 rounded-card" />
      </div>
    </div>
  );
}
