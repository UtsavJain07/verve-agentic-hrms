import { RingGauge } from "@/components/verve/ring-gauge";
import { formatCount, gaugeTone, percentOf, reserveTick } from "@/lib/ai/usage";

interface UsageRingProps {
  /** What is counted, such as "Requests". */
  label: string;
  used: number;
  limit: number | null | undefined;
  /** The share of the limit kept for interactive calls. */
  reserve: number;
  order: number;
  /** Writes the numbers, such as 1,234 as "1,234". */
  format?: (value: number) => string;
  /** The unit after the limit, such as "requests". */
  unit: string;
}

/**
 * A day's use against its limit as a ring, with a mark where the reserve
 * starts: background and evaluation calls stop there, interactive ones go
 * on to the limit. The numbers are always written out beside it.
 */
export function UsageRing({ label, used, limit, reserve, order, format = formatCount, unit }: UsageRingProps) {
  const tick = reserveTick(1 - reserve);
  const max = limit ?? 0;
  return (
    <figure data-testid="ai-usage-ring" data-label={label} className="flex flex-col items-center gap-2">
      <div className="relative">
        <RingGauge value={used} max={max} size="md" tone={gaugeTone(used, limit, reserve)} order={order}>
          <span className="text-lg font-semibold text-fg tabular-nums">{percentOf(used, limit)}</span>
        </RingGauge>
        {limit != null && limit > 0 && (
          <svg aria-hidden viewBox="0 0 100 100" className="pointer-events-none absolute inset-0 size-full">
            <line {...tick} className="stroke-surface-1" strokeWidth={4} strokeLinecap="round" />
            <line {...tick} className="stroke-fg" strokeWidth={1.75} strokeLinecap="round" />
          </svg>
        )}
      </div>
      <figcaption className="flex flex-col items-center text-center">
        <span className="text-sm font-medium text-fg">{label}</span>
        <span className="text-xs text-fg-muted tabular-nums">
          {limit != null && limit > 0 ? `${format(used)} of ${format(limit)} ${unit}` : `${format(used)} ${unit}, no daily limit`}
        </span>
      </figcaption>
    </figure>
  );
}
