import { Suspense } from "react";
import type { Metadata } from "next";

import { TeamBoard } from "@/components/attendance/team-board";
import { TeamBoardSkeleton } from "@/components/attendance/team-board-skeleton";
import { PermissionGate } from "@/components/admin/permission-gate";

export const metadata: Metadata = {
  title: "Team board",
};

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/**
 * Today's board for the people who lead a team: each direct report and how
 * their day is going. HR and admins can look at any team. Everything on it
 * is rendered on the server.
 */
export default function TeamBoardPage({ searchParams }: { searchParams: SearchParams }) {
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Attendance</p>
        <h1 className="text-3xl text-fg">Team board</h1>
        <p className="max-w-prose text-md text-fg-muted">A team on one day: who is in, who works from home and who is away.</p>
      </header>
      <Suspense fallback={<TeamBoardSkeleton />}>
        <PermissionGate permission="leave.approve" refusal="The team board is for people who lead a team.">
          <TeamBoard searchParams={searchParams} />
        </PermissionGate>
      </Suspense>
    </div>
  );
}
