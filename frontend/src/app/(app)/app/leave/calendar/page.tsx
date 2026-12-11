import { Suspense } from "react";
import type { Metadata } from "next";

import { TeamCalendar } from "@/components/leave/team-calendar";
import { TeamCalendarSkeleton } from "@/components/leave/team-calendar-skeleton";

export const metadata: Metadata = {
  title: "Team calendar",
};

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/**
 * Who on your team is out, day by day. It shows availability only: dates and
 * whether the leave is approved, never its kind or its reason.
 */
export default function TeamCalendarPage({ searchParams }: { searchParams: SearchParams }) {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Leave</p>
        <h1 className="text-3xl text-fg">Team calendar</h1>
        <p className="max-w-prose text-md text-fg-muted">Who on your team is out each day of the month, so plans can work around it.</p>
      </header>
      <Suspense fallback={<TeamCalendarSkeleton />}>
        <TeamCalendar searchParams={searchParams} />
      </Suspense>
    </div>
  );
}
