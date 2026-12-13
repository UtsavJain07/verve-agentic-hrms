"use client";

import { useQuery } from "@tanstack/react-query";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Skeleton } from "@/components/ui/skeleton";
import { formatInterviewTime } from "@/lib/recruiting/pipeline";
import { timelineOptions } from "@/lib/recruiting/queries";
import { newestFirst, timelineText } from "@/lib/recruiting/timeline";
import { useApiClock } from "@/lib/time/queries";

interface TimelinePanelProps {
  /** The application whose history is shown. */
  applicationId: string;
}

/** The company's time zone until the API's clock has answered. */
const COMPANY_TIME_ZONE = "Asia/Kolkata";

/** The candidate drawer's Timeline tab: the application's moves, interviews, scorecards and offer steps, newest first. */
export function TimelinePanel({ applicationId }: TimelinePanelProps) {
  const headingId = `timeline-${applicationId}`;
  const timeline = useQuery(timelineOptions(applicationId));
  const timeZone = useApiClock().data?.timeZone ?? COMPANY_TIME_ZONE;

  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-4 rounded-card border border-grout p-5" data-testid="timeline">
      <h3 id={headingId} className="text-lg text-fg">
        Timeline
      </h3>
      {timeline.isPending ? (
        <div role="status" className="flex flex-col gap-3">
          <span className="sr-only">Loading the timeline</span>
          <Skeleton className="h-10" />
          <Skeleton className="h-10" />
        </div>
      ) : timeline.isError ? (
        <InlineProblem error={timeline.error} onRetry={() => void timeline.refetch()} />
      ) : timeline.data.length === 0 ? (
        <p className="text-md text-fg-muted">Nothing has happened yet.</p>
      ) : (
        <ol className="flex flex-col gap-3">
          {newestFirst(timeline.data).map((entry, index) => (
            <li key={`${entry.at}-${index}`} className="flex flex-col gap-0.5 border-l-2 border-grout-strong pl-3">
              <span className="text-md text-fg">{timelineText(entry)}</span>
              {entry.note && <span className="text-sm whitespace-pre-line text-fg-muted">{entry.note}</span>}
              <span className="text-xs text-fg-muted">
                <time dateTime={entry.at}>{formatInterviewTime(entry.at, timeZone)}</time>
                {entry.actor && <> · {entry.actor}</>}
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
