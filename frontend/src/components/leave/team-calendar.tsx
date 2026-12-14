import Link from "next/link";
import { ChevronLeft, ChevronRight } from "lucide-react";

import { PageProblem } from "@/components/feedback/page-problem";
import { TeamPicker } from "@/components/org/team-picker";
import { Button } from "@/components/ui/button";
import { Tile } from "@/components/verve/tile";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { Settled } from "@/lib/api/request";
import type { Absence } from "@/lib/api/types";
import { ORG_DEPTH } from "@/lib/org/queries";
import { seesEveryTeam, teamFromQuery, teamLeadsIn, withQuery } from "@/lib/org/teams";
import { load, pageApi } from "@/lib/server/page-api";
import { getViewer } from "@/lib/server/viewer";
import type { MetaResponse } from "@/lib/system/types";
import { WEEKDAYS, addMonths, datesBetween, dayOfMonth, formatDayLong, formatMonth, isWeekend, monthEnd, monthKey, monthStart, parseMonthKey, weekdayIndex, yearOf } from "@/lib/time/calendar";
import { cn } from "@/lib/utils";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

type DayMark = "out" | "asked" | "out-half" | "asked-half";

const CALENDAR = "/app/leave/calendar";

// Full class strings, so Tailwind finds them when it scans the source.
const MARK_LOOK: Record<DayMark, { className: string; words: string }> = {
  out: { className: "bg-terracotta border-terracotta", words: "Out" },
  asked: { className: "border-terracotta border-dashed bg-terracotta/15", words: "Out, waiting for approval" },
  "out-half": { className: "border-terracotta bg-[linear-gradient(135deg,var(--terracotta)_50%,transparent_50%)]", words: "Out for half the day" },
  "asked-half": { className: "border-terracotta border-dashed bg-[linear-gradient(135deg,color-mix(in_srgb,var(--terracotta)_25%,transparent)_50%,transparent_50%)]", words: "Out for half the day, waiting for approval" },
};

/** Each person's days out, by date: approved or still asked, whole or half. */
function marksByPerson(absences: readonly Absence[], from: string, to: string): Map<string, Map<string, DayMark>> {
  const marks = new Map<string, Map<string, DayMark>>();
  for (const absence of absences) {
    const days = marks.get(absence.employee.id) ?? new Map<string, DayMark>();
    for (const date of datesBetween(absence.starts_on < from ? from : absence.starts_on, absence.ends_on > to ? to : absence.ends_on)) {
      const half = (date === absence.starts_on && absence.half_day_start) || (date === absence.ends_on && absence.half_day_end);
      const approved = absence.status === "approved";
      days.set(date, half ? (approved ? "out-half" : "asked-half") : approved ? "out" : "asked");
    }
    marks.set(absence.employee.id, days);
  }
  return marks;
}

/**
 * The month to show: the one the address names, else this month by the API's
 * clock. This server's own date is never used: the two can be days apart, or
 * months on a stack frozen at its anchor date. Without the API's clock, only a
 * month the address names can be shown.
 */
function monthToShow(asked: string | null, meta: Settled<MetaResponse>): Settled<string> {
  if (asked !== null) {
    return { ok: true, data: asked };
  }
  return meta.ok ? { ok: true, data: monthStart(meta.data.clock.today) } : meta;
}

/**
 * A team's month as a grid of tiles: one row per person, one column per day.
 * It shows only who is out and whether the leave is approved yet, never the
 * kind of leave or the reason. Rendered on the server; the month moves with
 * links, so the page needs no script of its own. HR and admins can choose
 * any team.
 */
export async function TeamCalendar({ searchParams }: { searchParams: SearchParams }) {
  const [query, api, viewer] = await Promise.all([searchParams, pageApi(), getViewer()]);
  const meta = await load(api.GET("/meta"));
  const today = meta.ok ? meta.data.clock.today : null;
  const asked = parseMonthKey(typeof query.month === "string" ? query.month : null);
  const shown = monthToShow(asked, meta);
  if (!shown.ok) {
    return <PageProblem problem={shown.problem} />;
  }
  const month = shown.data;
  const from = month;
  const to = monthEnd(month);
  const team = teamFromQuery(query.team);
  const picking = viewer !== null && seesEveryTeam(viewer);

  const [calendar, holidays, tree] = await Promise.all([
    load(api.GET("/leave/calendar", { params: { query: { from, to, team } } })),
    load(api.GET("/holidays", { params: { query: { year: yearOf(month) } } })),
    picking ? load(api.GET("/org/tree", { params: { query: { depth: ORG_DEPTH } } })) : null,
  ]);
  if (!calendar.ok) {
    return <PageProblem problem={calendar.problem} />;
  }
  const leads = tree?.ok ? teamLeadsIn(tree.data) : [];
  const monthHref = (shown: string | undefined) => withQuery(CALENDAR, { month: shown && monthKey(shown), team });
  const daysOff = new Map((holidays.ok ? holidays.data : []).filter((holiday) => !holiday.optional).map((holiday) => [holiday.date, holiday.name]));
  const dates = datesBetween(from, to);
  const marks = marksByPerson(calendar.data.absences, from, to);
  const monthName = formatMonth(month);

  return (
    <div className="flex flex-col gap-grout">
      {leads.length > 0 && (
        <TeamPicker action={CALENDAR} name="team" leads={leads} value={team} ownLabel="Your team" keep={{ month: asked ? monthKey(asked) : undefined }} />
      )}
      <nav aria-label="Month" className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-xl text-fg">{monthName}</h2>
        <div className="flex items-center gap-1">
          <Button asChild variant="ghost" size="icon">
            <Link href={monthHref(addMonths(month, -1))} aria-label="Previous month">
              <ChevronLeft aria-hidden />
            </Link>
          </Button>
          {today && monthStart(today) !== month && (
            <Button asChild variant="ghost" size="sm">
              <Link href={monthHref(undefined)}>This month</Link>
            </Button>
          )}
          <Button asChild variant="ghost" size="icon">
            <Link href={monthHref(addMonths(month, 1))} aria-label="Next month">
              <ChevronRight aria-hidden />
            </Link>
          </Button>
        </div>
      </nav>

      <Tile tilt={false} className="enter-tile">
        <div role="region" aria-label={`Who is out in ${monthName}`} tabIndex={0} className="-m-1 overflow-x-auto p-1">
          <table className="w-max border-separate border-spacing-1 text-left">
            <caption className="sr-only">
              Who is out each day of {monthName}. A filled tile is approved leave, a dashed one is still waiting for approval.
            </caption>
            <thead>
              <tr>
                <th scope="col" className="sticky left-0 z-10 min-w-48 bg-surface-1 pr-3 text-sm font-medium text-fg-muted">
                  Person
                </th>
                {dates.map((date) => (
                  <th key={date} scope="col" className={cn("w-8 text-center text-xs font-medium", date === today ? "text-terracotta" : "text-fg-muted")}>
                    <abbr title={formatDayLong(date)} className="flex flex-col items-center no-underline">
                      <span>{WEEKDAYS[weekdayIndex(date)]?.short.slice(0, 1)}</span>
                      <span className="text-sm text-fg tabular-nums">{dayOfMonth(date)}</span>
                    </abbr>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {calendar.data.members.map((member) => {
                const days = marks.get(member.id);
                return (
                  <tr key={member.id}>
                    <th scope="row" className="sticky left-0 z-10 bg-surface-1 pr-3 font-normal">
                      <span className="flex items-center gap-2.5">
                        <TileAvatar name={member.name} color={member.tile_color} size="xs" />
                        <span className="max-w-40 truncate text-md text-fg">{member.name}</span>
                      </span>
                    </th>
                    {dates.map((date) => {
                      const mark = days?.get(date);
                      const off = isWeekend(date) || daysOff.has(date);
                      return (
                        <td key={date} className="p-0">
                          <span
                            className={cn(
                              "block size-8 rounded-[7px] border",
                              mark ? MARK_LOOK[mark].className : off ? "border-grout bg-surface-3" : "border-grout bg-surface-2",
                              date === today && "outline-2 outline-offset-1 outline-terracotta",
                            )}
                          >
                            {mark && <span className="sr-only">{MARK_LOOK[mark].words}</span>}
                          </span>
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Tile>

      <ul aria-label="Legend" className="flex flex-wrap gap-x-5 gap-y-2 text-sm text-fg-muted">
        <LegendItem className={MARK_LOOK.out.className} label="Out" />
        <LegendItem className={MARK_LOOK.asked.className} label="Asked, not approved yet" />
        <LegendItem className={MARK_LOOK["out-half"].className} label="Half day" />
        <LegendItem className="border-grout bg-surface-3" label="Weekend or holiday" />
      </ul>
    </div>
  );
}

function LegendItem({ className, label }: { className: string; label: string }) {
  return (
    <li className="flex items-center gap-2">
      <span aria-hidden className={cn("size-4 rounded-[4px] border", className)} />
      {label}
    </li>
  );
}
