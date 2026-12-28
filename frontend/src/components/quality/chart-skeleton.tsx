import { Skeleton } from "@/components/ui/skeleton";

/** A chart's place while its code loads after the page: the same shape, and a word for screen readers. */
export function ChartSkeleton({ label, ratio = "720 / 300" }: { label: string; ratio?: string }) {
  return (
    <div role="status" className="w-full">
      <span className="sr-only">{label}</span>
      <Skeleton className="w-full rounded-card" style={{ aspectRatio: ratio }} />
    </div>
  );
}
