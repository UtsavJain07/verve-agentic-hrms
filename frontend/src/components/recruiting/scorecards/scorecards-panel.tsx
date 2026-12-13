"use client";

import { useQuery } from "@tanstack/react-query";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Skeleton } from "@/components/ui/skeleton";
import { scorecardsOptions } from "@/lib/recruiting/scorecards";

import { ScorecardSummary } from "./scorecard-summary";

interface ScorecardsPanelProps {
  /** The application whose scorecards are shown. */
  applicationId: string;
}

/**
 * The candidate drawer's Scorecards tab: what the interview panels made of
 * one application. While the viewer still has a scorecard of their own to
 * write, the others stay hidden, and the panel says so.
 */
export function ScorecardsPanel({ applicationId }: ScorecardsPanelProps) {
  const headingId = `scorecards-${applicationId}`;
  const summary = useQuery(scorecardsOptions(applicationId));
  let body;
  if (summary.isPending) {
    body = <Skeleton className="h-40" />;
  } else if (summary.isError) {
    body = <InlineProblem error={summary.error} onRetry={() => void summary.refetch()} />;
  } else {
    body = <ScorecardSummary summary={summary.data} />;
  }
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-4 rounded-card border border-grout p-5" data-testid="scorecards-panel">
      <h3 id={headingId} className="text-lg text-fg">
        Scorecards
      </h3>
      {body}
    </section>
  );
}
