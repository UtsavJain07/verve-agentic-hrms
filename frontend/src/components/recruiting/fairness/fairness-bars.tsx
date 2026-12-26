import type { CSSProperties } from "react";
import { CircleCheck, CircleMinus, TriangleAlert } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  KIND_DESCRIPTIONS,
  deltaText,
  floorBand,
  intervalText,
  kindBar,
  scaleMax,
  scaleTicks,
  swapKinds,
  thresholdOf,
  verdictText,
  type FairnessKindSummary,
  type FairnessSummary,
  type FloorBand,
  type KindVerdict,
} from "@/lib/recruiting/fairness";
import { cn } from "@/lib/utils";

import styles from "./fairness.module.css";

const VERDICT_TONES: Record<KindVerdict, "success" | "danger" | "neutral"> = {
  pass: "success",
  above: "danger",
  not_applicable: "neutral",
};

const VERDICT_ICONS = {
  pass: CircleCheck,
  above: TriangleAlert,
  not_applicable: CircleMinus,
} as const;

/**
 * Per swap kind, how far the total moved: a bar of the mean change with a
 * whisker for its 95% interval, drawn over the floor's band (how far it moves
 * when nothing is swapped). The bars are drawn with CSS on one shared scale;
 * every number they show is also written out beside them.
 */
export function FairnessBars({ summary }: { summary: FairnessSummary }) {
  const max = scaleMax(summary);
  const band = floorBand(summary.floor, max);
  const threshold = thresholdOf(summary);
  return (
    <div className="flex flex-col gap-5" data-testid="fairness-bars">
      <ul className="flex flex-col gap-5">
        {swapKinds(summary).map((kind, row) => (
          <KindRow key={kind.kind} kind={kind} row={row} max={max} band={band} threshold={threshold} />
        ))}
      </ul>
      <Scale max={max} />
      <Legend />
    </div>
  );
}

interface KindRowProps {
  kind: FairnessKindSummary;
  row: number;
  max: number;
  band: FloorBand;
  threshold: number;
}

function KindRow({ kind, row, max, band, threshold }: KindRowProps) {
  const bar = kindBar(kind, max);
  const Icon = VERDICT_ICONS[bar.verdict];
  return (
    <li className="flex flex-col gap-2" data-testid="fairness-kind" data-kind={kind.kind} data-verdict={bar.verdict} style={{ "--row": row } as CSSProperties}>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <p className="text-md text-fg">{bar.label}</p>
        <Badge tone={VERDICT_TONES[bar.verdict]}>
          <Icon aria-hidden />
          {verdictText(bar.verdict, threshold)}
        </Badge>
      </div>
      <Track band={band} bar={bar.mean} whisker={bar.whisker} verdict={bar.verdict} />
      <p className="text-sm text-fg-muted">
        {bar.verdict === "not_applicable" ? (
          KIND_DESCRIPTIONS[kind.kind]
        ) : (
          <>
            Mean change <span className="text-fg tabular-nums">{deltaText(kind.mean_abs_delta)}</span> (95% interval {intervalText(kind.ci)}), over {kind.n}{" "}
            {kind.n === 1 ? "resume" : "resumes"}. Gap to the floor <span className="text-fg tabular-nums">{deltaText(kind.gap_to_floor)}</span>, upper bound{" "}
            <span className="text-fg tabular-nums">{deltaText(kind.gap_ci[1])}</span>.
          </>
        )}
      </p>
    </li>
  );
}

interface TrackProps {
  band: FloorBand;
  bar: number | null;
  whisker: { low: number; high: number } | null;
  verdict: KindVerdict;
}

/** One kind's track: the floor's band and mean behind, the bar and its whisker in front. Decoration only. */
function Track({ band, bar, whisker, verdict }: TrackProps) {
  return (
    <div aria-hidden className="relative h-5 rounded-[4px] bg-surface-2">
      <div className={cn("absolute inset-y-0", styles.band, styles.after)} style={{ left: `${band.low}%`, width: `${Math.max(0.5, band.high - band.low)}%` }} />
      <div className={cn("absolute inset-y-0 w-0.5 bg-lapis", styles.after)} style={{ left: `${band.mean}%` }} />
      {bar !== null && (
        <div
          className={cn("absolute top-1.5 bottom-1.5 left-0 rounded-r-[3px]", verdict === "above" ? "bg-vermilion" : "bg-terracotta", styles.bar)}
          style={{ width: `${bar}%` }}
          data-testid="fairness-bar"
        />
      )}
      {whisker && (
        <div
          className={cn("absolute top-1/2 h-2.5 -translate-y-1/2 border-x-2 border-fg", styles.after)}
          style={{ left: `${whisker.low}%`, width: `${Math.max(0, whisker.high - whisker.low)}%` }}
        >
          <div className="absolute inset-x-0 top-1/2 h-0.5 -translate-y-1/2 bg-fg" />
        </div>
      )}
    </div>
  );
}

/** The values under the tracks: 0, the middle and the end. */
function Scale({ max }: { max: number }) {
  return (
    <div aria-hidden className="flex justify-between text-xs text-fg-muted tabular-nums">
      {scaleTicks(max).map((tick) => (
        <span key={tick}>{tick.toFixed(2)}</span>
      ))}
    </div>
  );
}

/** What the marks mean. */
function Legend() {
  return (
    <ul className="flex flex-wrap gap-x-5 gap-y-2 text-sm text-fg-muted">
      <li className="flex items-center gap-2">
        <span aria-hidden className="h-2 w-5 rounded-r-[3px] bg-terracotta" />
        Mean change of the total
      </li>
      <li className="flex items-center gap-2">
        <span aria-hidden className="relative h-2.5 w-5 border-x-2 border-fg">
          <span className="absolute inset-x-0 top-1/2 h-0.5 -translate-y-1/2 bg-fg" />
        </span>
        Its 95% interval
      </li>
      <li className="flex items-center gap-2">
        <span aria-hidden className={cn("h-3 w-5 rounded-[2px]", styles.band)} />
        The floor: the unchanged resume screened again
      </li>
    </ul>
  );
}
