import { useId, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { formatCount, type ModelUsage } from "@/lib/ai/usage";
import { formatLatency } from "@/lib/system/format";

import { BreakerBadge } from "./breaker-badge";
import { ClassBar } from "./class-bar";
import { UsageRing } from "./usage-ring";

function Stat({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-fg-muted">{label}</dt>
      <dd className="text-md text-fg tabular-nums">{children}</dd>
    </div>
  );
}

/** "28 requests · 7,400 tokens", or a dash when this process keeps no window for the model. */
function minuteText(usage: ModelUsage): string {
  if (usage.minute === null) {
    return "–";
  }
  const parts = [
    usage.minute.requests_left === null ? null : `${formatCount(usage.minute.requests_left)} requests`,
    usage.minute.tokens_left === null ? null : `${formatCount(usage.minute.tokens_left)} tokens`,
  ].filter((part) => part !== null);
  return parts.length > 0 ? parts.join(" · ") : "–";
}

/**
 * One chat model's day: requests against its daily request limit and tokens
 * against its daily token limit, each with the interactive reserve marked;
 * the calls by class; failures; latency; the minute window left; and its
 * breaker. Calls answered from its recordings are counted apart.
 */
export function ModelCard({ usage, reserve, order }: { usage: ModelUsage; reserve: number; order: number }) {
  const headingId = useId();
  return (
    <article
      data-testid="ai-usage-model"
      data-model={usage.model}
      data-replayed={usage.replayed}
      data-requests={usage.requests}
      aria-labelledby={headingId}
      className="enter-tile flex flex-col gap-5 rounded-card border border-grout bg-surface-1 p-5 shadow-glaze"
      style={{ "--stagger": Math.min(order, 11) }}
    >
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1">
          <h3 id={headingId} className="font-mono text-md text-fg [overflow-wrap:anywhere]">
            {usage.model}
          </h3>
          <p className="text-xs text-fg-muted">
            {usage.provider}
            {usage.tiers.length > 0 && ` · ${usage.tiers.join(", ")} tier${usage.tiers.length === 1 ? "" : "s"}`}
          </p>
        </div>
        <BreakerBadge state={usage.breaker} />
      </header>
      <div className="flex flex-wrap justify-around gap-4">
        <UsageRing label="Requests today" used={usage.requests} limit={usage.limits.rpd} reserve={reserve} order={order * 2} unit="requests" />
        <UsageRing label="Tokens today" used={usage.tokens_in + usage.tokens_out} limit={usage.limits.tpd} reserve={reserve} order={order * 2 + 1} unit="tokens" />
      </div>
      <ClassBar byClass={usage.by_class} unit="Requests" />
      <dl className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3">
        <Stat label="Rate limited (429)">{formatCount(usage.rate_limited)}</Stat>
        <Stat label="Failovers">{formatCount(usage.failovers)}</Stat>
        <Stat label="Errors">{formatCount(usage.errors)}</Stat>
        <Stat label="p50">{usage.p50_ms === null ? "–" : formatLatency(usage.p50_ms)}</Stat>
        <Stat label="p95">{usage.p95_ms === null ? "–" : formatLatency(usage.p95_ms)}</Stat>
        <Stat label="This minute, left">{minuteText(usage)}</Stat>
      </dl>
      <footer className="flex flex-wrap items-center justify-between gap-2 text-xs text-fg-muted">
        <Badge tone={usage.replayed > 0 ? "ai" : "neutral"} data-testid="ai-usage-replayed" data-count={usage.replayed}>
          {formatCount(usage.replayed)} replayed, counted apart
        </Badge>
        {usage.limits_source && <span>Limits: {usage.limits_source}</span>}
      </footer>
    </article>
  );
}
