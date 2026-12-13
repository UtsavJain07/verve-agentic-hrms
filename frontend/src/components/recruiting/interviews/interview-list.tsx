import { useId } from "react";
import Link from "next/link";
import { Building2, CalendarClock, Video } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  COMPANY_ZONE,
  COMPANY_ZONE_NAME,
  dayHeading,
  formatTimeRange,
  groupInterviews,
  interviewBadge,
  kindLabel,
  modeLabel,
  scorecardsIn,
  type InterviewDay,
  type InterviewView,
} from "@/lib/recruiting/interviews";
import { cn } from "@/lib/utils";

interface InterviewListProps {
  interviews: readonly InterviewView[];
  /** The API's clock: what is still to come, and which scorecards are due. */
  now: number;
  /** The company's date, for "Today" and "Tomorrow". */
  today: string;
  /** Show each panel's progress ("2 of 3 scorecards in"), for lists of other people's interviews. */
  showProgress?: boolean;
}

/**
 * Interviews by day: those still to come (the one under way included)
 * soonest first, then those that are over, latest first. Each row links to
 * the interview's page and says where it stands for the viewer, such as a
 * scorecard that is due. Times are company time, with the zone written.
 */
export function InterviewList({ interviews, now, today, showProgress = false }: InterviewListProps) {
  const { upcoming, past } = groupInterviews(interviews, now);
  return (
    <div className="flex flex-col gap-10" data-testid="interview-list">
      <ListSection title="Coming up" days={upcoming} empty="No interviews coming up." now={now} today={today} showProgress={showProgress} />
      <ListSection title="Past" days={past} empty="No past interviews." now={now} today={today} showProgress={showProgress} />
    </div>
  );
}

interface ListSectionProps {
  title: string;
  days: InterviewDay[];
  empty: string;
  now: number;
  today: string;
  showProgress: boolean;
}

function ListSection({ title, days, empty, now, today, showProgress }: ListSectionProps) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-4">
      <h2 id={headingId} className="text-xl text-fg">
        {title}
      </h2>
      {days.length === 0 ? (
        <p className="flex items-center gap-2.5 rounded-tile border border-dashed border-grout-strong px-4 py-5 text-md text-fg-muted">
          <CalendarClock aria-hidden className="size-4" />
          {empty}
        </p>
      ) : (
        days.map((day) => (
          <div key={day.date} className="flex flex-col gap-2" data-testid="interview-day">
            <h3 className="text-sm font-medium text-fg-muted">{dayHeading(day.date, today)}</h3>
            <ul className="flex flex-col gap-2">
              {day.interviews.map((interview) => (
                <InterviewRow key={interview.id} interview={interview} now={now} showProgress={showProgress} />
              ))}
            </ul>
          </div>
        ))
      )}
    </section>
  );
}

function InterviewRow({ interview, now, showProgress }: { interview: InterviewView; now: number; showProgress: boolean }) {
  const badge = interviewBadge(interview, now);
  const cancelled = interview.status === "cancelled";
  const ModeIcon = interview.mode === "video" ? Video : Building2;
  return (
    <li data-testid="interview-row" data-interview-id={interview.id}>
      <Link
        href={`/app/recruiting/interviews/${interview.id}`}
        className="grid gap-x-4 gap-y-1.5 rounded-tile border border-grout bg-surface-1 px-4 py-3 transition-colors duration-hover hover:bg-surface-2 sm:grid-cols-[8.5rem_minmax(0,1fr)_auto] sm:items-center"
      >
        <span className="text-md text-fg tabular-nums">
          <time dateTime={interview.startsAt}>{formatTimeRange(interview.startsAt, interview.endsAt)}</time>{" "}
          <abbr title={COMPANY_ZONE_NAME} className="text-fg-muted no-underline">
            {COMPANY_ZONE}
          </abbr>
        </span>
        <span className="flex min-w-0 flex-col gap-0.5">
          <span className={cn("truncate text-md font-medium text-fg", cancelled && "line-through")}>{interview.candidateName}</span>
          <span className="truncate text-sm text-fg-muted">
            {kindLabel(interview.kind)} for {interview.jobTitle}
          </span>
        </span>
        <span className="flex flex-wrap items-center gap-2 sm:justify-end">
          <span className="flex items-center gap-1.5 text-sm text-fg-muted">
            <ModeIcon aria-hidden className="size-3.5" />
            {interview.mode === "onsite" && interview.location ? interview.location : modeLabel(interview.mode)}
          </span>
          {showProgress && !cancelled && <span className="text-sm text-fg-muted">{scorecardsIn(interview)}</span>}
          {badge && <Badge tone={badge.tone}>{badge.label}</Badge>}
        </span>
      </Link>
    </li>
  );
}
