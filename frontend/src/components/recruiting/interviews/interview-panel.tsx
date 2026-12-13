"use client";

import { useRef, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { CalendarPlus } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { ApplicationStage } from "@/lib/api/types";
import {
  applicationInterviewsOptions,
  formatSlot,
  interviewBadge,
  kindLabel,
  modeLabel,
  type InterviewView,
} from "@/lib/recruiting/interviews";
import { applicationOptions } from "@/lib/recruiting/queries";

import { InterviewActions } from "./interview-actions";
import { useCompanyClock } from "./use-company-clock";

/* The scheduler loads when first opened. */
const InterviewScheduler = dynamic(() => import("./interview-scheduler"), { ssr: false });

/** The stages at which an application takes interviews. */
const INTERVIEW_STAGES: readonly ApplicationStage[] = ["screening", "interview"];

interface InterviewPanelProps {
  /** The application whose interviews are shown. */
  applicationId: string;
  /** Whether the viewer may schedule, reschedule and cancel them: the hiring manager, HR and admins. */
  canSchedule: boolean;
}

/** The candidate drawer's Interviews tab: one application's interviews, with their panels. */
export function InterviewPanel({ applicationId, canSchedule }: InterviewPanelProps) {
  const headingId = `interviews-${applicationId}`;
  const interviews = useQuery(applicationInterviewsOptions(applicationId));
  const application = useQuery(applicationOptions(applicationId));
  const { today, now } = useCompanyClock();
  const [scheduling, setScheduling] = useState(false);
  const scheduleButton = useRef<HTMLButtonElement>(null);

  const stage = application.data?.stage;
  const candidate = application.data?.candidate;
  const takesInterviews = stage !== undefined && INTERVIEW_STAGES.includes(stage);

  let body;
  if (interviews.isPending) {
    body = <Skeleton className="h-28" />;
  } else if (interviews.isError) {
    body = <InlineProblem error={interviews.error} onRetry={() => void interviews.refetch()} />;
  } else if (interviews.data.length === 0) {
    body = <p className="text-md text-fg-muted">No interviews yet.</p>;
  } else {
    body = (
      <ul className="flex flex-col gap-2">
        {interviews.data.map((interview) => (
          <InterviewRow key={interview.id} interview={interview} canSchedule={canSchedule} today={today} now={now} />
        ))}
      </ul>
    );
  }

  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-4 rounded-card border border-grout p-5" data-testid="interview-panel">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 id={headingId} className="text-lg text-fg">
          Interviews
        </h3>
        {canSchedule && takesInterviews && (
          <Button ref={scheduleButton} type="button" size="sm" onClick={() => setScheduling(true)}>
            <CalendarPlus aria-hidden />
            Schedule interview
          </Button>
        )}
      </div>
      {body}
      {canSchedule && stage !== undefined && !takesInterviews && (
        <p className="text-sm text-fg-muted">Interviews are scheduled while the application is at Screening or Interview.</p>
      )}
      {scheduling && candidate && (
        <InterviewScheduler
          target={{
            purpose: "schedule",
            applicationId,
            candidateName: candidate.name,
            kind: stage === "screening" ? "screening_call" : "technical",
          }}
          today={today}
          now={now}
          onClose={() => setScheduling(false)}
          returnFocus={scheduleButton}
        />
      )}
    </section>
  );
}

interface InterviewRowProps {
  interview: InterviewView;
  canSchedule: boolean;
  today: string;
  now: number;
}

/** One interview: its kind and time, where, the panel (with the scorecards that are in), and what can be done with it. */
function InterviewRow({ interview, canSchedule, today, now }: InterviewRowProps) {
  const slotId = `interview-${interview.id}-slot`;
  const badge = interviewBadge(interview, now);
  const where = interview.mode === "onsite" && interview.location ? `At the office: ${interview.location}` : modeLabel(interview.mode);
  const panel = interview.panel.map((seat) => (seat.submittedAt ? `${seat.person.name} (scorecard in)` : seat.person.name)).join(", ");
  return (
    <li className="flex flex-col gap-2.5 rounded-tile border border-grout bg-surface-1 px-4 py-3" data-testid="application-interview" data-interview-id={interview.id}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 flex-col gap-0.5">
          <p id={slotId} className="text-md font-medium text-fg">
            {kindLabel(interview.kind)}, {formatSlot(interview.startsAt, interview.endsAt)}
          </p>
          <p className="text-sm text-fg-muted">{where}</p>
          <p className="text-sm text-fg-muted">Panel: {panel}</p>
        </div>
        {badge && <Badge tone={badge.tone}>{badge.label}</Badge>}
      </div>
      {interview.status === "cancelled" && interview.cancelReason && <p className="text-sm text-fg-muted">Cancelled: “{interview.cancelReason}”</p>}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Link
          href={`/app/recruiting/interviews/${interview.id}`}
          aria-describedby={slotId}
          className="text-sm text-terracotta underline-offset-4 hover:underline"
        >
          Open the interview
        </Link>
        {canSchedule && interview.status === "scheduled" && <InterviewActions interview={interview} today={today} now={now} describedBy={slotId} />}
      </div>
    </li>
  );
}
