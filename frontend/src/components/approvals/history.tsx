"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { History as HistoryIcon, LoaderCircle } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { AgentMark } from "@/components/verve/agent-mark";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { Approval } from "@/lib/api/types";
import { APPROVAL_STATUS_LABELS, APPROVAL_STATUS_TONES, requesterName, subjectOf } from "@/lib/approvals/format";
import { historyOptions } from "@/lib/approvals/queries";
import { agentActionOf } from "@/lib/approvals/subjects";
import { useMinuteClock } from "@/lib/browser/use-minute-clock";
import { formatRelativeTime } from "@/lib/notifications/format";

/** Decided requests you can see, newest first: yours to decide and your own. */
export function History() {
  const history = useInfiniteQuery(historyOptions());
  const now = useMinuteClock();

  if (history.isPending) {
    return (
      <div role="status" className="flex flex-col gap-2">
        <span className="sr-only">Loading the history</span>
        {Array.from({ length: 4 }, (_, index) => (
          <Skeleton key={index} className="h-20" />
        ))}
      </div>
    );
  }
  if (history.isError) {
    return <InlineProblem error={history.error} onRetry={() => void history.refetch()} />;
  }

  // Waiting requests belong to the inbox; the history is what has been settled.
  const decided = history.data.pages.flatMap((page) => page.items).filter((approval) => approval.status !== "pending");
  return (
    <section aria-labelledby="history-heading" className="flex flex-col gap-4">
      <h2 id="history-heading" className="sr-only">
        Decided requests
      </h2>
      {decided.length === 0 ? (
        <p className="flex items-center gap-2.5 rounded-tile border border-dashed border-grout-strong px-4 py-6 text-md text-fg-muted">
          <HistoryIcon aria-hidden className="size-4" />
          No decisions yet.
        </p>
      ) : (
        <ul className="flex flex-col gap-2">
          {decided.map((approval) => (
            <HistoryRow key={approval.id} approval={approval} now={now} />
          ))}
        </ul>
      )}
      {history.hasNextPage && (
        <Button type="button" variant="secondary" className="self-start" disabled={history.isFetchingNextPage} onClick={() => void history.fetchNextPage()}>
          {history.isFetchingNextPage && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
          Show older decisions
        </Button>
      )}
    </section>
  );
}

function HistoryRow({ approval, now }: { approval: Approval; now: number }) {
  const requester = approval.requested_by;
  return (
    <li className="flex items-start gap-3 rounded-tile border border-grout bg-surface-1 px-4 py-3" data-testid="history-item">
      {agentActionOf(approval) ? (
        <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-[7px] border border-lapis/40 bg-lapis/12">
          <AgentMark className="size-3" />
        </span>
      ) : (
        <TileAvatar name={requester.name} color={requester.tile_color} size="sm" />
      )}
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-md font-medium text-fg">{requesterName(approval)}</span>
          <Badge tone={APPROVAL_STATUS_TONES[approval.status]}>{APPROVAL_STATUS_LABELS[approval.status]}</Badge>
          {approval.decided_at && <span className="text-sm text-fg-muted">{formatRelativeTime(approval.decided_at, now)}</span>}
        </p>
        <p className="text-sm text-fg-muted">{subjectOf(approval)}</p>
        {approval.decision_note && <p className="text-sm text-fg">Note: {approval.decision_note}</p>}
      </div>
    </li>
  );
}
