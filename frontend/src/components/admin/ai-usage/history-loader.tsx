"use client";

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui/skeleton";
import { afterPageLoad } from "@/lib/browser/after-load";

/** The history as an outline while its code and its days arrive. */
export function HistorySkeleton() {
  return (
    <div role="status" className="flex flex-col gap-4" data-testid="ai-usage-history-loading">
      <span className="sr-only">Loading the last 14 days of AI usage</span>
      <Skeleton className="h-7 w-40 rounded-chip" />
      <div className="grid gap-grout md:grid-cols-2">
        {Array.from({ length: 2 }, (_, index) => (
          <Skeleton key={index} className="h-80 rounded-card" />
        ))}
      </div>
    </div>
  );
}

/*
 * The last 14 days under today's cards. Its code, and with it the request for
 * GET /admin/ai-usage/history?days=14, arrive once the page itself has
 * loaded, so the page's first download stays as it was.
 */
const HistoryView = dynamic(() => afterPageLoad().then(() => import("./history-chart")), {
  ssr: false,
  loading: () => <HistorySkeleton />,
});

export function HistoryLoader() {
  return <HistoryView />;
}
