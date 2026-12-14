"use client";

import { useId } from "react";
import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Badge } from "@/components/ui/badge";
import { DEFAULT_RESERVE, formatCount, formatUsd, isChatModel, MODE_DETAILS, MODE_LABELS, recordSourceNote, usageOptions, type AiUsage } from "@/lib/ai/usage";
import { formatCalendarDate, formatClockTime } from "@/lib/system/format";

import { ModelCard } from "./model-card";
import { NeuronsCard } from "./neurons-card";
import { OtherModels } from "./other-models";
import { UsageSkeleton } from "./usage-skeleton";

function Overview({ usage, updatedAt }: { usage: AiUsage; updatedAt: number }) {
  const replayed = usage.models.reduce((sum, model) => sum + model.replayed, 0);
  const counted = usage.models.reduce((sum, model) => sum + model.requests, 0);
  const recordNote = recordSourceNote(usage.mode, usage.record_source);
  return (
    <section data-testid="ai-usage-overview" data-mode={usage.mode} aria-label="Today" className="flex flex-col gap-4 rounded-card border border-grout bg-surface-1 p-5">
      <div className="flex flex-wrap items-center gap-3">
        <Badge tone={usage.mode === "live" || usage.mode === "record" ? "brand" : "ai"} data-testid="ai-usage-mode">
          {MODE_LABELS[usage.mode]}
        </Badge>
        {recordNote && <span className="text-sm text-fg-muted">{recordNote}</span>}
        <span className="ml-auto inline-flex items-center gap-1.5 text-xs text-fg-muted">
          <RefreshCw aria-hidden className="size-3.5" />
          Updated {formatClockTime(updatedAt)} · refreshes every 30 seconds
        </span>
      </div>
      <p className="text-md text-fg-muted">{MODE_DETAILS[usage.mode]}</p>
      <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">Day (UTC)</dt>
          <dd className="text-md text-fg">{formatCalendarDate(usage.day)}</dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">Calls the models answered</dt>
          <dd className="text-md text-fg tabular-nums">{formatCount(counted)}</dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">Replayed, counted apart</dt>
          <dd className="text-md text-fg tabular-nums" data-testid="ai-usage-replayed-total">
            {formatCount(replayed)}
          </dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-xs text-fg-muted">At list prices</dt>
          <dd className="text-md text-fg tabular-nums">{usage.cost_equivalent_usd === null ? "–" : formatUsd(usage.cost_equivalent_usd)}</dd>
        </div>
      </dl>
    </section>
  );
}

/**
 * Today's model calls against the free limits: each chat model's requests
 * and tokens, the embedding and reranking allowance, and the models without
 * daily limits, asked again every 30 seconds.
 */
export function UsageCard() {
  const usage = useQuery(usageOptions());
  const chatId = useId();
  if (usage.isPending) {
    return <UsageSkeleton />;
  }
  if (usage.isError && usage.data === undefined) {
    return <InlineProblem error={usage.error} onRetry={() => void usage.refetch()} />;
  }
  const data = usage.data;
  if (data === undefined) {
    return <UsageSkeleton />;
  }
  const reserve = data.neurons.interactive_reserve > 0 ? data.neurons.interactive_reserve : DEFAULT_RESERVE;
  const chatModels = data.models.filter(isChatModel);
  const otherModels = data.models.filter((model) => !isChatModel(model));
  return (
    <div data-testid="ai-usage" className="flex flex-col gap-10">
      <Overview usage={data} updatedAt={usage.dataUpdatedAt} />
      {usage.isError && <InlineProblem error={usage.error} onRetry={() => void usage.refetch()} />}
      <section aria-labelledby={chatId} className="flex flex-col gap-4">
        <header className="flex flex-col gap-1">
          <h2 id={chatId} className="text-xl text-fg">
            Chat models
          </h2>
          <p className="max-w-prose text-sm text-fg-muted">
            The mark on each ring is where background and evaluation calls stop: the last {Math.round(reserve * 100)}% of every daily limit is kept for
            people asking questions.
          </p>
        </header>
        <div className="grid gap-grout md:grid-cols-2 xl:grid-cols-3">
          {chatModels.map((model, index) => (
            <ModelCard key={model.model} usage={model} reserve={reserve} order={index} />
          ))}
          <NeuronsCard neurons={data.neurons} order={chatModels.length} />
        </div>
      </section>
      <OtherModels models={otherModels} />
    </div>
  );
}
