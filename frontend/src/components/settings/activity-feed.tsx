"use client";

import { useQuery } from "@tanstack/react-query";
import { Activity, Terminal } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { QueryProvider } from "@/components/providers/query-provider";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import type { McpCall } from "@/lib/api/types";
import { formatEventTime } from "@/lib/audit/format";
import { CALL_STATUS_LABELS, CALL_STATUS_TONES, latencyText } from "@/lib/settings/activity";
import { activityOptions } from "@/lib/settings/queries";

/**
 * The calls your MCP clients made, newest first, as they happen: polled every
 * 5 seconds while the page is in view. Each row is keyed by its call, so only
 * rows that arrive later mount, and fade in; with reduced motion the fade is
 * all there is.
 */
export default function ActivityFeed() {
  return (
    <QueryProvider>
      <Feed />
    </QueryProvider>
  );
}

function Feed() {
  const activity = useQuery(activityOptions());
  if (activity.isPending) {
    return (
      <div role="status">
        <span className="sr-only">Loading the activity</span>
        <Skeleton className="h-40" />
      </div>
    );
  }
  if (activity.isError && activity.data === undefined) {
    return <InlineProblem error={activity.error} onRetry={() => void activity.refetch()} />;
  }
  const calls = activity.data?.items ?? [];
  return (
    <div className="flex flex-col gap-2" data-testid="activity-feed">
      <p className="flex items-center gap-2 text-sm text-fg-muted">
        <Activity aria-hidden className="size-4" />
        Updates every 5 seconds while this page is open.
      </p>
      {calls.length === 0 ? <NoCalls /> : <CallTable calls={calls} />}
    </div>
  );
}

function NoCalls() {
  return (
    <p className="flex items-start gap-2.5 rounded-tile border border-dashed border-grout-strong px-4 py-6 text-md text-fg-muted" data-testid="no-activity">
      <Terminal aria-hidden className="mt-0.5 size-4 shrink-0" />
      <span>
        No calls yet. To try a token, open the MCP Inspector tab above, export VERVE_TOKEN in a terminal and run its first line: the call shows up here within
        seconds.
      </span>
    </p>
  );
}

const CELL = "px-3 py-2 text-left align-middle";

function CallTable({ calls }: { calls: readonly McpCall[] }) {
  return (
    <div className="overflow-x-auto rounded-tile border border-grout">
      <table className="w-full min-w-[40rem] text-md">
        <caption className="sr-only">Recent calls from your MCP clients, newest first</caption>
        <thead className="bg-surface-2 text-sm text-fg-muted">
          <tr>
            <th scope="col" className={CELL}>
              Time
            </th>
            <th scope="col" className={CELL}>
              Token
            </th>
            <th scope="col" className={CELL}>
              Call
            </th>
            <th scope="col" className={CELL}>
              Status
            </th>
            <th scope="col" className={`${CELL} text-right`}>
              Took
            </th>
          </tr>
        </thead>
        <tbody>
          {calls.map((call) => (
            <CallRow key={call.id} call={call} />
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CallRow({ call }: { call: McpCall }) {
  return (
    <tr
      className="border-t border-grout animate-[fade-in_var(--transition-duration-ui)_ease-out]"
      data-testid="activity-call"
      data-method={call.method}
      data-status={call.status}
      data-token-id={call.token_id}
    >
      <td className={`${CELL} whitespace-nowrap text-fg-muted tabular-nums`}>
        <time dateTime={call.at}>{formatEventTime(call.at)}</time>
      </td>
      <td className={`${CELL} text-fg`}>
        {call.token_name}
        {call.client_name && <span className="block text-sm text-fg-muted">{call.client_name}</span>}
      </td>
      <td className={CELL}>
        <code className="font-mono text-sm text-fg">{call.method}</code>
        {call.target && <span className="block font-mono text-sm break-all text-fg-muted">{call.target}</span>}
      </td>
      <td className={CELL}>
        <Badge tone={CALL_STATUS_TONES[call.status]}>{CALL_STATUS_LABELS[call.status]}</Badge>
        {call.error_code && <span className="block text-xs text-fg-muted">{call.error_code}</span>}
      </td>
      <td className={`${CELL} text-right whitespace-nowrap text-fg-muted tabular-nums`}>{latencyText(call.latency_ms)}</td>
    </tr>
  );
}
