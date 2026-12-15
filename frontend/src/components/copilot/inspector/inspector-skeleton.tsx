import { Skeleton } from "@/components/ui/skeleton";
import { graphSize } from "@/lib/copilot/graph";

/** The Inspector as outlines of the same size: the header, the graph, the replay bar and the timeline. */
export function InspectorSkeleton() {
  const { width, height } = graphSize("full");
  return (
    <div role="status" className="flex flex-col gap-10">
      <span className="sr-only">Loading the run</span>
      <Skeleton className="h-56 rounded-card" />
      <div className="flex flex-col gap-4">
        <Skeleton className="h-7 w-28" />
        <Skeleton className="w-full rounded-card" style={{ aspectRatio: `${width} / ${height}` }} />
        <Skeleton className="h-24 rounded-tile" />
      </div>
      <div className="flex flex-col gap-2">
        {Array.from({ length: 6 }, (_, index) => (
          <Skeleton key={index} className="h-7" />
        ))}
      </div>
    </div>
  );
}
