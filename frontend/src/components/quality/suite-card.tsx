import type { ReactNode } from "react";
import Link from "next/link";
import { ArrowRight } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { MetricView, SuiteCard as SuiteCardData } from "@/lib/api/types";
import { DIRECTION_WORDS, formatCount, formatInterval, formatRunDate, formatValue } from "@/lib/quality/format";
import { runHref } from "@/lib/quality/links";

import { ModeBadge } from "./mode-badge";

/** "0.82 (95% CI 0.74–0.88)": the figure large, its interval beside it. */
function Headline({ metric }: { metric: MetricView }) {
  const interval = formatInterval(metric);
  return (
    <div className="flex flex-col gap-1">
      <p data-testid="suite-headline" className="flex flex-wrap items-baseline gap-x-2">
        <span className="enter-rise text-4xl font-semibold tracking-tight text-fg tabular-nums">{formatValue(metric)}</span>
        {interval && <span className="text-md text-fg-muted tabular-nums">({interval})</span>}
      </p>
      <p className="text-md text-fg-muted">
        {metric.label} · {DIRECTION_WORDS[metric.direction]}
      </p>
      {metric.judged && metric.quotable === false && (
        <Badge tone="warning" className="mt-1">
          Not quotable: judge agreement below the bar
        </Badge>
      )}
    </div>
  );
}

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-fg-muted">{term}</dt>
      <dd className="text-md text-fg tabular-nums">{children}</dd>
    </div>
  );
}

/**
 * One suite on the overview, in the KPI tile's style: its latest run's
 * headline number with the 95% interval, how many items it rests on, how
 * the run reached the models, when it finished, and the way into its
 * drill-down. A suite with no run loaded says so.
 */
export function SuiteCard({ card, order }: { card: SuiteCardData; order: number }) {
  const headingId = `suite-${card.suite}`;
  const hasRun = card.status === "ok" && card.run_id !== null;
  return (
    <article
      aria-labelledby={headingId}
      data-testid="suite-card"
      data-suite={card.suite}
      data-status={card.status}
      data-run-id={card.run_id ?? undefined}
      className="enter-tile flex flex-col gap-4 rounded-card border border-grout bg-surface-1 p-5 shadow-glaze"
      style={{ "--stagger": Math.min(order, 11) }}
    >
      <h3 id={headingId} className="text-lg text-fg">
        {card.label}
      </h3>
      {!hasRun ? (
        <p className="py-6 text-md text-fg-muted">No runs loaded yet</p>
      ) : (
        <>
          {card.headline ? <Headline metric={card.headline} /> : <p className="py-2 text-md text-fg-muted">The run does not report its headline metric.</p>}
          {card.mode !== null && <ModeBadge mode={card.mode} fakeSourced={card.fake_sourced ?? false} />}
          <dl className="grid grid-cols-2 gap-3">
            <Fact term="Items (N)">{card.n === null ? "–" : formatCount(card.n)}</Fact>
            <Fact term="Finished">{card.finished_at === null ? "–" : <time dateTime={card.finished_at}>{formatRunDate(card.finished_at)}</time>}</Fact>
          </dl>
          {/* The name is set, not built from a hidden span: in a flex link the browser puts a space
              between the text and such a span ("Open the run : Policy answers"). */}
          <Link
            href={runHref(card.run_id!)}
            data-testid="suite-run-link"
            aria-label={`Open the run: ${card.label}`}
            className="mt-auto inline-flex w-fit items-center gap-1.5 py-1 text-md text-terracotta underline-offset-4 hover:underline"
          >
            Open the run
            <ArrowRight aria-hidden className="size-4" />
          </Link>
        </>
      )}
    </article>
  );
}
