import type { Metadata } from "next";
import Link from "next/link";
import { CalendarRange } from "lucide-react";

import { LeaveLoader } from "@/components/leave/leave-loader";
import { Button } from "@/components/ui/button";

export const metadata: Metadata = {
  title: "Leave",
};

/**
 * Your leave: balances, applying with a live preview, and your requests.
 * The heading is part of the prerendered page; the rest runs in the browser.
 */
export default function LeavePage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col gap-3">
          <p className="eyebrow enter-rise">Time and leave</p>
          <h1 className="text-3xl text-fg">Leave</h1>
          <p className="max-w-prose text-md text-fg-muted">See what you have left, plan time off with a live preview, and keep track of your requests.</p>
        </div>
        <Button asChild variant="secondary">
          <Link href="/app/leave/calendar">
            <CalendarRange aria-hidden />
            Team calendar
          </Link>
        </Button>
      </header>
      <LeaveLoader />
    </div>
  );
}
