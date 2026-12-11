import Link from "next/link";
import { ChevronLeft, ChevronRight } from "lucide-react";

import { PageProblem } from "@/components/feedback/page-problem";
import { TeamPicker } from "@/components/org/team-picker";
import { Button } from "@/components/ui/button";
import { Tile } from "@/components/verve/tile";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { AttendanceStatus, TeamMemberDay } from "@/lib/api/types";
import { ORG_DEPTH } from "@/lib/org/queries";
import { seesEveryTeam, teamFromQuery, teamLeadsIn, withQuery } from "@/lib/org/teams";
import { load, pageApi } from "@/lib/server/page-api";
import { getViewer } from "@/lib/server/viewer";
import { STATUS_LOOK, formatClock, formatDuration, statusOf } from "@/lib/time/attendance";
import { addDays, formatDayLong, isIsoDate } from "@/lib/time/calendar";

import { StatusMark } from "./status-mark";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/** Why the board is empty: nobody reports to the person whose team it is. */
function emptyTeamText(otherTeam: boolean, canChoose: boolean): string {
  if (otherTeam) {
    return "Nobody reports to this person directly, so there is no team to show.";
  }
  return canChoose
    ? "Nobody reports to you directly. Choose a team above to see its day."
    : "Nobody reports to you directly, so there is no team to show.";
}

/** The totals shown across the top, in this order. */
const SUMMARY: readonly AttendanceStatus[] = ["present", "wfh", "on_leave", "absent"];

/** "Clocked in 09:12" and the like: what a member's day says beyond its status. */
function dayNote(member: TeamMemberDay, timeZone: string): string {
  const { day } = member;
  if (day.check_in) {
    const until = day.check_out ? `, out ${formatClock(day.check_out, timeZone)}` : ", still in";
    const worked = typeof day.minutes === "number" ? ` (${formatDuration(day.minutes)})` : "";
    return `In ${formatClock(day.check_in, timeZone)}${until}${worked}`;
  }
  if (member.on_leave) {
    return "On approved leave";
  }
  return day.holiday ?? "";
}

const BOARD = "/app/attendance/team";

/**
 * A manager's team on one day, rendered on the server: who is in, at home,
 * on leave or not in yet. The day moves with links, so the page needs no
 * script of its own. HR and admins can choose any team.
 */
export async function TeamBoard({ searchParams }: { searchParams: SearchParams }) {
  const [query, api, viewer] = await Promise.all([searchParams, pageApi(), getViewer()]);
  const asked = typeof query.date === "string" && isIsoDate(query.date) ? query.date : undefined;
  const manager = teamFromQuery(query.manager);
  const picking = viewer !== null && seesEveryTeam(viewer);
  const [board, meta, tree] = await Promise.all([
    load(api.GET("/attendance/team", { params: { query: { date: asked, manager } } })),
    load(api.GET("/meta")),
    picking ? load(api.GET("/org/tree", { params: { query: { depth: ORG_DEPTH } } })) : null,
  ]);
  if (!board.ok) {
    return <PageProblem problem={board.problem} />;
  }
  const { date, members, totals } = board.data;
  const timeZone = meta.ok ? meta.data.clock.timezone : "Asia/Kolkata";
  const today = meta.ok ? meta.data.clock.today : date;
  const leads = tree?.ok ? teamLeadsIn(tree.data) : [];
  const lead = leads.find((item) => item.id === manager);
  const dayHref = (day: string | undefined) => withQuery(BOARD, { date: day, manager });

  return (
    <div className="flex flex-col gap-grout">
      {leads.length > 0 && <TeamPicker action={BOARD} name="manager" leads={leads} value={manager} ownLabel="Your direct reports" keep={{ date: asked }} />}
      <nav aria-label="Day" className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-xl text-fg">{formatDayLong(date)}</h2>
        <div className="flex items-center gap-1">
          <Button asChild variant="ghost" size="icon">
            <Link href={dayHref(addDays(date, -1))} aria-label="Previous day">
              <ChevronLeft aria-hidden />
            </Link>
          </Button>
          {date !== today && (
            <Button asChild variant="ghost" size="sm">
              <Link href={dayHref(undefined)}>Today</Link>
            </Button>
          )}
          {date < today && (
            <Button asChild variant="ghost" size="icon">
              <Link href={dayHref(addDays(date, 1))} aria-label="Next day">
                <ChevronRight aria-hidden />
              </Link>
            </Button>
          )}
        </div>
      </nav>

      <ul aria-label="Totals" className="grid gap-grout sm:grid-cols-2 lg:grid-cols-4">
        {SUMMARY.map((status, index) => (
          <li key={status} className="enter-tile" style={{ "--stagger": index }}>
            <Tile className="h-full">
              <p className="font-sans text-3xl font-semibold text-fg tabular-nums">{totals[status] ?? 0}</p>
              <StatusMark status={status} className="mt-1 text-fg-muted" />
            </Tile>
          </li>
        ))}
      </ul>

      <Tile tilt={false} className="enter-tile" style={{ "--stagger": 4 }}>
        {members.length === 0 ? (
          <p className="text-md text-fg-muted">{emptyTeamText(manager !== undefined, leads.length > 0)}</p>
        ) : (
          <ul aria-label={lead ? `${lead.name}'s team` : "Your team"} className="flex flex-col divide-y divide-grout">
            {members.map((member) => {
              const status = statusOf(member.day);
              return (
                <li key={member.employee.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3">
                  <TileAvatar name={member.employee.name} color={member.employee.tile_color} size="sm" />
                  <div className="flex min-w-0 flex-1 flex-col">
                    <Link href={`/app/people/${member.employee.id}`} className="truncate text-base font-medium text-fg hover:underline">
                      {member.employee.name}
                    </Link>
                    <p className="truncate text-sm text-fg-muted">{member.employee.title}</p>
                  </div>
                  <p className="text-sm text-fg-muted">{dayNote(member, timeZone)}</p>
                  <StatusMark status={status} className="w-44" />
                </li>
              );
            })}
          </ul>
        )}
      </Tile>
      <p className="text-sm text-fg-muted">
        {STATUS_LOOK.none.label} means the person has not clocked in yet, or the day is still to come.
      </p>
    </div>
  );
}
