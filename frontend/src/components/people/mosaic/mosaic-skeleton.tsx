import { Skeleton } from "@/components/ui/skeleton";

const BLOCK_HEIGHTS = ["h-72", "h-48", "h-48", "h-40", "h-40", "h-36"] as const;

/** The mosaic's department blocks as shimmering outlines while everyone loads. */
export function MosaicSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-6">
      <span className="sr-only">Loading the mosaic</span>
      <Skeleton className="h-7 w-[28rem] max-w-full" />
      <div className="columns-1 gap-grout md:columns-2 2xl:columns-3 [&>div]:mb-grout">
        {BLOCK_HEIGHTS.map((height, index) => (
          <Skeleton key={index} className={`${height} break-inside-avoid rounded-card`} />
        ))}
      </div>
    </div>
  );
}
