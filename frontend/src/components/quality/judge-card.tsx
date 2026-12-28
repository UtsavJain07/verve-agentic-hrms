import { CircleCheck, CircleSlash, Hourglass } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { JudgeCard as JudgeCardData, MetricView } from "@/lib/api/types";
import { formatInterval, formatN, formatValue } from "@/lib/quality/format";
import { NOT_CALIBRATED, QUOTE_RULE, TUNING_NOTE, quoteVerdict } from "@/lib/quality/judge";

/** The two agreements the judge is measured by, in the card's order. */
export const MEASURES = [
  { key: "correctness", label: "Correctness, weighted κ" },
  { key: "grounded", label: "Groundedness, κ" },
] as const;

/** "Quotable" or "Not quotable", with the reason in words beside it. */
export function QuoteBadge({ metric, tuning }: { metric: MetricView; tuning: boolean }) {
  if (tuning) {
    return (
      <span className="flex flex-wrap items-center gap-x-2 gap-y-1" data-testid="quote-badge" data-quotable="false">
        <Badge tone="warning">
          <Hourglass aria-hidden />
          Not quotable
        </Badge>
        <span className="text-xs text-fg-muted">tuning labels are never quoted</span>
      </span>
    );
  }
  const verdict = quoteVerdict(metric);
  return (
    <span className="flex flex-wrap items-center gap-x-2 gap-y-1" data-testid="quote-badge" data-quotable={verdict.quotable ? "true" : "false"}>
      <Badge tone={verdict.quotable ? "success" : "warning"}>
        {verdict.quotable ? <CircleCheck aria-hidden /> : <CircleSlash aria-hidden />}
        {verdict.quotable ? "Quotable" : "Not quotable"}
      </Badge>
      <span className="text-xs text-fg-muted">{verdict.reason}</span>
    </span>
  );
}

/** One κ: its value with the interval, and whether it may be quoted. */
function Agreement({ label, metric, tuning }: { label: string; metric: MetricView; tuning: boolean }) {
  const interval = formatInterval(metric);
  return (
    <div className="flex flex-col gap-1.5" data-testid="judge-measure">
      <dt className="text-sm text-fg-muted">{label}</dt>
      <dd className="flex flex-col gap-1.5">
        <span className="flex flex-wrap items-baseline gap-x-2">
          <span className="text-3xl font-semibold tracking-tight text-fg tabular-nums">{formatValue(metric)}</span>
          {interval && <span className="text-md text-fg-muted tabular-nums">({interval})</span>}
        </span>
        <QuoteBadge metric={metric} tuning={tuning} />
      </dd>
    </div>
  );
}

/**
 * Whether the evaluation judge may be trusted: "Not yet calibrated" until
 * the owner's hand labels are in; then weighted κ for correctness and plain
 * κ for groundedness, each with its interval and whether numbers graded by
 * the judge may be quoted, and why.
 */
export function JudgeCard({ judge, order }: { judge: JudgeCardData; order: number }) {
  const calibrated = judge.state !== "not_calibrated" && (judge.correctness !== null || judge.grounded !== null);
  const tuning = judge.state === "tuning";
  return (
    <article
      aria-labelledby="judge-card-heading"
      data-testid="judge-card"
      data-state={judge.state}
      className="enter-tile flex flex-col gap-4 rounded-card border border-grout bg-surface-1 p-5 shadow-glaze"
      style={{ "--stagger": Math.min(order, 11) }}
    >
      <h3 id="judge-card-heading" className="text-lg text-fg">
        Judge calibration
      </h3>
      {!calibrated ? (
        <p className="flex items-start gap-2 py-2 text-md text-fg" data-testid="judge-not-calibrated">
          <Hourglass aria-hidden className="mt-1 size-4 shrink-0 text-fg-muted" />
          {NOT_CALIBRATED}
        </p>
      ) : (
        <>
          {tuning && <p className="text-sm text-fg-muted">{TUNING_NOTE}</p>}
          <dl className="flex flex-col gap-4">
            {MEASURES.map(({ key, label }) => {
              const metric = judge[key];
              return metric === null ? null : <Agreement key={key} label={label} metric={metric} tuning={tuning} />;
            })}
          </dl>
          {judge.n !== null && <p className="text-sm text-fg-muted">{formatN(judge.n)} labelled answers compared</p>}
        </>
      )}
      <p className="mt-auto text-sm text-fg-muted">{QUOTE_RULE}</p>
    </article>
  );
}
