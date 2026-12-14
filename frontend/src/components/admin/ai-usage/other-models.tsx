import { useId } from "react";

import { formatCount, type ModelUsage } from "@/lib/ai/usage";
import { formatLatency } from "@/lib/system/format";

import { BreakerBadge } from "./breaker-badge";

/** The models without daily request and token limits (embedding, reranking and the stand-ins), one row each. */
export function OtherModels({ models }: { models: readonly ModelUsage[] }) {
  const headingId = useId();
  if (models.length === 0) {
    return null;
  }
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-3">
      <h2 id={headingId} className="text-xl text-fg">
        Embedding, reranking and stand-in models
      </h2>
      <div className="overflow-x-auto rounded-card border border-grout bg-surface-1">
        <table className="w-full min-w-[44rem] text-left text-md">
          <thead className="text-xs text-fg-muted">
            <tr className="border-b border-grout">
              <th scope="col" className="px-4 py-2.5 font-medium">
                Model
              </th>
              <th scope="col" className="px-4 py-2.5 text-right font-medium">
                Calls
              </th>
              <th scope="col" className="px-4 py-2.5 text-right font-medium">
                Replayed
              </th>
              <th scope="col" className="px-4 py-2.5 text-right font-medium">
                429s
              </th>
              <th scope="col" className="px-4 py-2.5 text-right font-medium">
                Errors
              </th>
              <th scope="col" className="px-4 py-2.5 text-right font-medium">
                p50 · p95
              </th>
              <th scope="col" className="px-4 py-2.5 font-medium">
                Breaker
              </th>
            </tr>
          </thead>
          <tbody>
            {models.map((usage) => (
              <tr key={usage.model} data-testid="ai-usage-model" data-model={usage.model} data-replayed={usage.replayed} data-requests={usage.requests} className="border-b border-grout last:border-0">
                <th scope="row" className="px-4 py-2.5 font-normal">
                  <span className="block font-mono text-sm text-fg">{usage.model}</span>
                  <span className="block text-xs text-fg-muted">{usage.provider}</span>
                </th>
                <td className="px-4 py-2.5 text-right tabular-nums">{formatCount(usage.requests)}</td>
                <td className="px-4 py-2.5 text-right tabular-nums" data-testid="ai-usage-replayed" data-count={usage.replayed}>
                  {formatCount(usage.replayed)}
                </td>
                <td className="px-4 py-2.5 text-right tabular-nums">{formatCount(usage.rate_limited)}</td>
                <td className="px-4 py-2.5 text-right tabular-nums">{formatCount(usage.errors)}</td>
                <td className="px-4 py-2.5 text-right whitespace-nowrap tabular-nums">
                  {usage.p50_ms === null ? "–" : formatLatency(usage.p50_ms)} · {usage.p95_ms === null ? "–" : formatLatency(usage.p95_ms)}
                </td>
                <td className="px-4 py-2.5">
                  <BreakerBadge state={usage.breaker} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
