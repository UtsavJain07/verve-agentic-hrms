import { Suspense } from "react";
import type { Metadata } from "next";

import { AttendanceLoader } from "@/components/attendance/attendance-loader";
import { TeamBoardLink } from "@/components/attendance/team-board-link";

export const metadata: Metadata = {
  title: "Attendance",
};

/**
 * Your attendance: today's clock, the month as tiles, and your records. The
 * heading is part of the prerendered page; the rest runs in the browser.
 */
export default function AttendancePage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col gap-3">
          <p className="eyebrow enter-rise">Time and leave</p>
          <h1 className="text-3xl text-fg">Attendance</h1>
          <p className="max-w-prose text-md text-fg-muted">Clock in and out, see your month at a glance, and fix a day the record got wrong.</p>
        </div>
        <Suspense fallback={null}>
          <TeamBoardLink />
        </Suspense>
      </header>
      <AttendanceLoader />
    </div>
  );
}
