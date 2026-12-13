"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { useViewer } from "@/components/session/viewer-provider";
import { SegmentedChoice } from "@/components/ui/segmented-choice";
import { interviewsOptions } from "@/lib/recruiting/interviews";
import { can } from "@/lib/session/viewer";
import { addDays } from "@/lib/time/calendar";

import { InterviewList } from "./interview-list";
import { InterviewsSkeleton } from "./interviews-skeleton";
import { useCompanyClock } from "./use-company-clock";

/** How far back the past interviews go. */
export const PAST_DAYS = 30;

type Scope = "mine" | "all";

const SCOPES: readonly { value: Scope; label: string }[] = [
  { value: "mine", label: "Mine" },
  { value: "all", label: "Everyone's" },
];

/**
 * The viewer's interviews, coming up and past, with "Scorecard due" where
 * theirs is still to write. People who hire can switch to everyone's, which
 * also shows each panel's progress.
 */
export function InterviewsContent() {
  const viewer = useViewer();
  const seesAll = can(viewer, "recruiting.read");
  const [scope, setScope] = useState<Scope>("mine");
  const { today, now, ready } = useCompanyClock();
  const shown: Scope = seesAll ? scope : "mine";
  const interviews = useQuery({ ...interviewsOptions({ scope: shown, from: addDays(today, -PAST_DAYS) }), enabled: ready });

  let list;
  if (interviews.isError) {
    list = <InlineProblem error={interviews.error} onRetry={() => void interviews.refetch()} />;
  } else if (interviews.isPending) {
    list = <InterviewsSkeleton />;
  } else {
    list = <InterviewList interviews={interviews.data} now={now} today={today} showProgress={shown === "all"} />;
  }

  return (
    <div className="flex flex-col gap-8" data-testid="interviews-content">
      {seesAll && <SegmentedChoice legend="Whose interviews" choices={SCOPES} value={shown} onChange={setScope} className="w-full max-w-xs" />}
      {list}
      <p className="text-sm text-fg-muted">Past interviews go back {PAST_DAYS} days.</p>
    </div>
  );
}
