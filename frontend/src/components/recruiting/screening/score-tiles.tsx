import { SCORE_MAX, tileFills, totalText } from "@/lib/recruiting/screening";
import { cn } from "@/lib/utils";

interface ScoreTilesProps {
  /** A total (two decimals) or a criterion's whole score, 0 to 3. */
  value: number;
  /** Totals show two decimals; criterion scores are whole. */
  kind: "total" | "score";
  className?: string;
}

/**
 * A score out of 3 as three small tiles, filled as far as the score goes
 * (2.4 fills two and 40% of the third), with the number beside them. The
 * tiles are decoration: the words carry the score.
 */
export function ScoreTiles({ value, kind, className }: ScoreTilesProps) {
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)} data-testid="score-tiles" data-value={value}>
      <span aria-hidden className="inline-flex gap-1">
        {tileFills(value).map((fill, index) => (
          <span key={index} className="relative size-3.5 overflow-hidden rounded-[4px] bg-surface-3">
            <span className="absolute inset-y-0 left-0 bg-terracotta" style={{ width: `${Math.round(fill * 100)}%` }} />
          </span>
        ))}
      </span>
      <span className="text-md text-fg tabular-nums">
        {kind === "total" ? totalText(value) : value}
        <span className="text-fg-muted">
          <span aria-hidden> / </span>
          <span className="sr-only"> out of </span>
          {SCORE_MAX}
        </span>
      </span>
    </span>
  );
}
