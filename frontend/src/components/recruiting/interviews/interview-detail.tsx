"use client";

import { useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, ExternalLink } from "lucide-react";
import { toast } from "sonner";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { PageProblem } from "@/components/feedback/page-problem";
import { ScorecardForm } from "@/components/recruiting/scorecards/scorecard-form";
import { ScorecardSummary } from "@/components/recruiting/scorecards/scorecard-summary";
import { useViewer } from "@/components/session/viewer-provider";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { ApplicationSource } from "@/lib/api/types";
import { idempotencyKeys } from "@/lib/performance/idempotency";
import { toDisplayProblem, type Problem } from "@/lib/problem";
import {
  COMPANY_ZONE_NAME,
  companyDateOf,
  formatSlot,
  interviewBadge,
  interviewOptions,
  kindLabel,
  modeLabel,
  type InterviewView,
} from "@/lib/recruiting/interviews";
import { applicationOptions, requisitionOptions, resumeFileUrl, resumeOptions } from "@/lib/recruiting/queries";
import { scorecardsChanged, scorecardsOptions, submitScorecard, type ScorecardBody } from "@/lib/recruiting/scorecards";
import { can, type Viewer } from "@/lib/session/viewer";
import { formatDayShort } from "@/lib/time/calendar";

import { InterviewActions } from "./interview-actions";
import { InterviewSkeleton } from "./interview-skeleton";
import { useCompanyClock } from "./use-company-clock";

/** What a 404 means here: the interview is gone, or the viewer is not one who may see it. */
const NOT_FOUND: Problem = {
  type: "urn:verve:problem:not-found",
  title: "Interview not found",
  status: 404,
  detail: "It may have been removed, or it is not one you can open: an interview is for its panel, the hiring manager and HR.",
};

const SOURCE_TEXT: Record<ApplicationSource, string> = {
  careers: "through the careers page",
  referral: "through a referral",
  sourced: "found by the hiring team",
  agency: "through an agency",
};

/**
 * One interview: what and when, the panel with each seat's scorecard, the
 * candidate, the viewer's scorecard form while their seat is open, and the
 * panel's scorecards (hidden until the viewer's own is in).
 */
export function InterviewDetail({ id }: { id: string }) {
  const viewer = useViewer();
  const interview = useQuery(interviewOptions(id));
  const { today, now } = useCompanyClock();
  // HR and admins move and cancel any interview; a manager only those for the jobs they hire for.
  const managesAll = can(viewer, "recruiting.manage");
  const requisition = useQuery({
    ...requisitionOptions(interview.data?.requisitionId ?? ""),
    enabled: interview.data?.status === "scheduled" && !managesAll && can(viewer, "recruiting.write"),
  });

  if (interview.isPending) {
    return <InterviewSkeleton />;
  }
  if (interview.isError) {
    const problem = toDisplayProblem(interview.error);
    return <PageProblem problem={problem.status === 404 ? NOT_FOUND : problem} />;
  }
  const data = interview.data;
  const hiresForIt = requisition.data !== undefined && requisition.data.hiringManager.id === viewer.employee?.id;
  const canChange = data.status === "scheduled" && (managesAll || hiresForIt);

  return (
    <div className="flex flex-col gap-8" data-testid="interview-detail">
      <Summary
        interview={data}
        now={now}
        actions={canChange && <InterviewActions interview={data} today={today} now={now} describedBy="interview-summary" />}
      />
      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="flex min-w-0 flex-col gap-8">
          <YourScorecard interview={data} />
          <PanelScorecards applicationId={data.applicationId} />
        </div>
        <div className="flex min-w-0 flex-col gap-8">
          <PanelSeats interview={data} viewer={viewer} />
          <Candidate applicationId={data.applicationId} />
        </div>
      </div>
    </div>
  );
}

function Summary({ interview, now, actions }: { interview: InterviewView; now: number; actions: ReactNode }) {
  const badge = interviewBadge(interview, now);
  return (
    <section aria-labelledby="interview-summary" className="glaze flex flex-col gap-5 rounded-card p-5 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1">
          <h2 id="interview-summary" className="text-2xl text-fg">
            {kindLabel(interview.kind)} with {interview.candidateName}
          </h2>
          <p className="text-md text-fg-muted">For {interview.jobTitle}</p>
        </div>
        {badge && <Badge tone={badge.tone}>{badge.label}</Badge>}
      </div>
      <dl className="grid gap-4 sm:grid-cols-3">
        <div className="flex flex-col gap-0.5">
          <dt className="text-sm text-fg-muted">When</dt>
          <dd className="text-md text-fg">
            <time dateTime={interview.startsAt}>{formatSlot(interview.startsAt, interview.endsAt)}</time>
            <span className="sr-only"> ({COMPANY_ZONE_NAME})</span>
          </dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-sm text-fg-muted">Where</dt>
          <dd className="text-md text-fg">
            <Where interview={interview} />
          </dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-sm text-fg-muted">Scheduled by</dt>
          <dd className="text-md text-fg">{interview.scheduledBy}</dd>
        </div>
      </dl>
      {interview.status === "cancelled" && (
        <p className="border-l-2 border-grout-strong pl-3 text-md text-fg-muted">
          Cancelled{interview.cancelReason ? `: “${interview.cancelReason}”` : "."}
        </p>
      )}
      {actions}
    </section>
  );
}

function Where({ interview }: { interview: InterviewView }) {
  if (interview.mode === "onsite") {
    return <>At the office{interview.location ? `: ${interview.location}` : ""}</>;
  }
  if (interview.meetingLink && interview.status === "scheduled") {
    return (
      <a href={interview.meetingLink} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 text-terracotta underline-offset-4 hover:underline">
        Join the video call
        <ExternalLink aria-hidden className="size-3.5" />
        <span className="sr-only">(opens in a new tab)</span>
      </a>
    );
  }
  return <>{modeLabel(interview.mode)}</>;
}

/** The viewer's scorecard: the form while their seat is open, a note once it is in, nothing when they are not on the panel. */
function YourScorecard({ interview }: { interview: InterviewView }) {
  const queryClient = useQueryClient();
  const [keys] = useState(idempotencyKeys);
  if (interview.mySeat === null) {
    return null;
  }

  let body;
  if (interview.mySeat === "submitted") {
    body = <p className="text-md text-fg-muted">Your scorecard is in. It is final: to correct it, send HR a note.</p>;
  } else if (interview.status === "cancelled") {
    body = <p className="text-md text-fg-muted">The interview was cancelled, so there is no scorecard to write.</p>;
  } else {
    const submit = async (scorecard: ScorecardBody) => {
      await submitScorecard(interview.id, scorecard, keys.keyFor(interview.id, scorecard));
      keys.settled(interview.id, scorecard);
      await scorecardsChanged(queryClient);
      toast.success("Scorecard submitted. The panel's scorecards are open to you now.");
    };
    body = <ScorecardForm candidateName={interview.candidateName} onSubmit={submit} />;
  }
  return (
    <section aria-labelledby="your-scorecard" className="flex flex-col gap-4">
      <h2 id="your-scorecard" className="text-xl text-fg">
        Your scorecard
      </h2>
      {body}
    </section>
  );
}

function PanelScorecards({ applicationId }: { applicationId: string }) {
  const summary = useQuery(scorecardsOptions(applicationId));
  let body;
  if (summary.isPending) {
    body = <Skeleton className="h-48" />;
  } else if (summary.isError) {
    body = <InlineProblem error={summary.error} onRetry={() => void summary.refetch()} />;
  } else {
    body = <ScorecardSummary summary={summary.data} />;
  }
  return (
    <section aria-labelledby="panel-scorecards" className="flex flex-col gap-4">
      <h2 id="panel-scorecards" className="text-xl text-fg">
        Scorecards
      </h2>
      <p className="-mt-2 text-sm text-fg-muted">Every scorecard for this application, from each of its interviews.</p>
      {body}
    </section>
  );
}

/** Who sits on the panel, and what is known of their scorecards: a panelist sees only their own seat's. */
function PanelSeats({ interview, viewer }: { interview: InterviewView; viewer: Viewer }) {
  const mine = viewer.employee?.id;
  const knowsAll = interview.mySeat === null && can(viewer, "recruiting.read");
  return (
    <section aria-labelledby="interview-panel" className="flex flex-col gap-3">
      <h2 id="interview-panel" className="text-xl text-fg">
        Panel
      </h2>
      <ul className="flex flex-col gap-2">
        {interview.panel.map((seat) => {
          const isMe = seat.person.id === mine;
          let status: ReactNode = null;
          if (seat.submittedAt) {
            status = <Badge tone="success">Scorecard in</Badge>;
          } else if (isMe && interview.mySeat === "open" && interview.status !== "cancelled") {
            status = <Badge tone="warning">Yours to write</Badge>;
          } else if (knowsAll && interview.status !== "cancelled") {
            status = <Badge>Not in yet</Badge>;
          }
          return (
            <li key={seat.person.id} className="flex items-center gap-3 rounded-tile border border-grout bg-surface-1 px-3 py-2.5" data-testid="panel-seat">
              <TileAvatar name={seat.person.name} color={seat.person.tileColor} size="sm" />
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="truncate text-md text-fg">
                  {seat.person.name}
                  {isMe && " (you)"}
                </span>
                {seat.person.title && <span className="truncate text-xs text-fg-muted">{seat.person.title}</span>}
              </span>
              {status}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** The candidate in brief, from the application, with their resume to download when there is one. */
function Candidate({ applicationId }: { applicationId: string }) {
  const application = useQuery(applicationOptions(applicationId));
  const resume = useQuery(resumeOptions(applicationId));
  let body;
  if (application.isPending) {
    body = <Skeleton className="h-40" />;
  } else if (application.isError) {
    body = <InlineProblem error={application.error} onRetry={() => void application.refetch()} />;
  } else {
    const { candidate, appliedAt, source, coverNote } = application.data;
    body = (
      <div className="flex flex-col gap-3">
        <dl className="flex flex-col gap-2.5">
          <div className="flex flex-col gap-0.5">
            <dt className="text-sm text-fg-muted">Name</dt>
            <dd className="text-md text-fg">{candidate.name}</dd>
          </div>
          <div className="flex flex-col gap-0.5">
            <dt className="text-sm text-fg-muted">Email</dt>
            <dd className="text-md break-all text-fg">
              <a href={`mailto:${candidate.email}`} className="underline-offset-4 hover:underline">
                {candidate.email}
              </a>
            </dd>
          </div>
          {candidate.location && (
            <div className="flex flex-col gap-0.5">
              <dt className="text-sm text-fg-muted">Lives in</dt>
              <dd className="text-md text-fg">{candidate.location}</dd>
            </div>
          )}
          <div className="flex flex-col gap-0.5">
            <dt className="text-sm text-fg-muted">Applied</dt>
            <dd className="text-md text-fg">
              {formatDayShort(companyDateOf(appliedAt))}, {SOURCE_TEXT[source]}
            </dd>
          </div>
        </dl>
        {coverNote && <p className="border-l-2 border-grout-strong pl-3 text-md break-words whitespace-pre-line text-fg-muted">{coverNote}</p>}
        {resume.data && (
          <a href={resumeFileUrl(applicationId)} className="inline-flex w-fit items-center gap-1.5 text-md text-terracotta underline-offset-4 hover:underline">
            <Download aria-hidden className="size-4" />
            Download the resume
          </a>
        )}
        {resume.data === null && <p className="text-sm text-fg-muted">No resume on file.</p>}
      </div>
    );
  }
  return (
    <section aria-labelledby="interview-candidate" className="flex flex-col gap-3">
      <h2 id="interview-candidate" className="text-xl text-fg">
        Candidate
      </h2>
      {body}
    </section>
  );
}
