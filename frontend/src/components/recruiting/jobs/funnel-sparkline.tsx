import { FUNNEL_BOX, funnelBarLabel, funnelBarPath, funnelBars, funnelLabel } from "@/lib/recruiting/funnel";
import type { StageCounts } from "@/lib/recruiting/types";
import { cn } from "@/lib/utils";

/**
 * A job's candidates by stage, Applied to Hired, as five small bars. It shows
 * the funnel's shape at a glance: the counts are in its label for screen
 * readers, and each bar names its stage and count on hover. An empty stage
 * keeps a thin grey stub, so the five places always read as five.
 */
export function FunnelSparkline({ counts, className }: { counts: StageCounts; className?: string }) {
  const { width, height } = FUNNEL_BOX;
  return (
    <svg role="img" aria-label={funnelLabel(counts)} viewBox={`0 0 ${width} ${height}`} width={width} height={height} className={cn("shrink-0", className)} data-testid="funnel-sparkline">
      {funnelBars(counts).map((bar) => (
        <g key={bar.stage} data-stage={bar.stage} data-count={bar.count}>
          <title>{funnelBarLabel(bar)}</title>
          {/* The whole column answers the pointer, so an empty stage's stub shows its tooltip too. */}
          <rect x={bar.x} y={0} width={bar.width} height={height} fill="transparent" />
          <path d={funnelBarPath(bar)} className={bar.count > 0 ? "fill-terracotta" : "fill-grout-strong"} />
        </g>
      ))}
    </svg>
  );
}
