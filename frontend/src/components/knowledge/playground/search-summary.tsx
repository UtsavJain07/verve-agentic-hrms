import { useId, type ReactNode } from "react";
import { CircleCheck, SearchX, Timer, TriangleAlert } from "lucide-react";

import { DEGRADATION_LABELS, formatScore, MODE_LABELS, thresholdSourceOf, timingRows, verdictOf, type SearchExplain } from "@/lib/knowledge/search";
import { cn } from "@/lib/utils";

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-fg-muted">{label}</dt>
      <dd className="text-md text-fg tabular-nums">{children}</dd>
    </div>
  );
}

/**
 * The abstention check (the mode, the best score against τ, where τ comes
 * from and whether the question would get the abstention), what was worked
 * around, and how long each stage took.
 */
export function SearchSummary({ explain }: { explain: SearchExplain }) {
  const headingId = useId();
  const timingsId = useId();
  const check = explain.abstention;
  const timings = timingRows(explain.timings_ms);
  return (
    <div className="grid gap-grout lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
      <section
        data-testid="playground-abstention"
        data-abstain={check.abstain ? "true" : "false"}
        aria-labelledby={headingId}
        className={cn("flex flex-col gap-4 rounded-card border p-5", check.abstain ? "border-marigold/45 bg-marigold/8" : "border-jade/40 bg-jade/6")}
      >
        <h2 id={headingId} className="flex items-center gap-2 text-lg text-fg">
          {check.abstain ? <SearchX aria-hidden className="size-5 text-marigold" /> : <CircleCheck aria-hidden className="size-5 text-jade" />}
          {verdictOf(check)}
        </h2>
        <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          <Fact label="Mode">{MODE_LABELS[explain.mode]}</Fact>
          <Fact label="Top score">{formatScore(check.top_score)}</Fact>
          <Fact label="τ">{formatScore(check.threshold)}</Fact>
          <Fact label="τ comes from">{thresholdSourceOf(check.source)}</Fact>
        </dl>
        <dl className="grid gap-4 sm:grid-cols-2">
          <Fact label="Embedded with">
            <span className="font-mono text-sm [overflow-wrap:anywhere]">{explain.embedding_model ?? "not embedded"}</span>
          </Fact>
          <Fact label="Reranked by">
            <span className="font-mono text-sm [overflow-wrap:anywhere]">{explain.reranker_model ?? "not reranked"}</span>
          </Fact>
        </dl>
        {explain.degraded.length > 0 && (
          <ul data-testid="playground-degraded" aria-label="Worked around" className="flex flex-wrap gap-2">
            {explain.degraded.map((degradation) => (
              <li key={degradation} className="inline-flex items-center gap-1.5 rounded-chip border border-marigold/45 bg-marigold/12 px-2.5 py-1 text-xs text-fg">
                <TriangleAlert aria-hidden className="size-3.5 text-marigold" />
                {DEGRADATION_LABELS[degradation]}
              </li>
            ))}
          </ul>
        )}
      </section>
      <section data-testid="playground-timings" aria-labelledby={timingsId} className="flex flex-col gap-3 rounded-card border border-grout bg-surface-1 p-5">
        <h2 id={timingsId} className="flex items-center gap-2 text-lg text-fg">
          <Timer aria-hidden className="size-5 text-fg-muted" />
          Timings
        </h2>
        {timings.length === 0 ? (
          <p className="text-md text-fg-muted">No timings were recorded.</p>
        ) : (
          <dl className="flex flex-col gap-1.5">
            {timings.map((row) => (
              <div key={row.label} className="flex items-baseline justify-between gap-4 text-md">
                <dt className="text-fg-muted">{row.label}</dt>
                <dd className="font-mono text-sm text-fg tabular-nums">{row.ms} ms</dd>
              </div>
            ))}
          </dl>
        )}
      </section>
    </div>
  );
}
