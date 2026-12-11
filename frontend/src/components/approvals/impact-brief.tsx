import { TriangleAlert } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { ImpactBrief as Impact } from "@/lib/api/types";
import { formatDayShort } from "@/lib/time/calendar";
import { IMPACT_FLAG_TEXT, formatDayCount, formatDays } from "@/lib/time/leave";
import { cn } from "@/lib/utils";

/** Below this share of the team in, coverage is shown as a warning. */
const LOW_COVERAGE = 60;

/**
 * What approving would mean: the team's lowest coverage over the leave and
 * each day's, who else is out, the requester's balance before and after,
 * and any policy points to weigh.
 */
export function ImpactBrief({ impact }: { impact: Impact }) {
  const low = impact.coverage < LOW_COVERAGE;
  return (
    <section aria-labelledby="impact-heading" className="flex flex-col gap-4 rounded-tile border border-grout bg-surface-2/60 p-4" data-testid="impact-brief">
      <h3 id="impact-heading" className="text-base font-medium text-fg">
        Impact brief
      </h3>
      <dl className="grid gap-3 sm:grid-cols-3">
        <Stat label="Lowest coverage" value={`${impact.coverage}%`} detail={`of a team of ${impact.team_size} in`} warn={low} />
        <Stat
          label="Balance after"
          value={formatDayCount(impact.balance_after)}
          detail={`${formatDays(impact.balance_before)} now${Number(impact.pending_days) > 0 ? `, ${formatDays(impact.pending_days)} waiting` : ""}`}
          warn={Number(impact.balance_after) < 0}
        />
        <Stat label="Also out" value={String(impact.team_out.length)} detail={impact.team_out.length === 1 ? "teammate on these days" : "teammates on these days"} />
      </dl>

      {impact.days.length > 0 && (
        <ul aria-label="Coverage by day" className="flex flex-col gap-1.5">
          {impact.days.map((day) => (
            <li key={day.date} className="grid grid-cols-[5.5rem_minmax(0,1fr)_7.5rem] items-center gap-3 text-sm">
              <span className="text-fg-muted">{formatDayShort(day.date)}</span>
              <span aria-hidden className="h-2 overflow-hidden rounded-chip bg-surface-3">
                <span className={cn("grow-bar block h-full rounded-chip", day.coverage < LOW_COVERAGE ? "bg-marigold" : "bg-jade")} style={{ width: `${day.coverage}%` }} />
              </span>
              <span className="text-fg tabular-nums">
                {day.coverage}% in, {day.out} out
              </span>
            </li>
          ))}
        </ul>
      )}

      {impact.team_out.length > 0 && (
        <ul aria-label="Teammates also out" className="flex flex-wrap gap-x-4 gap-y-2">
          {impact.team_out.map((absence) => (
            <li key={`${absence.employee.id}-${absence.starts_on}`} className="flex items-center gap-2 text-sm">
              <TileAvatar name={absence.employee.name} color={absence.employee.tile_color} size="xs" />
              <span className="text-fg">{absence.employee.name}</span>
              <span className="text-fg-muted">
                {formatDayShort(absence.starts_on)}
                {absence.ends_on !== absence.starts_on && ` to ${formatDayShort(absence.ends_on)}`}
                {absence.status === "pending" ? ", not approved yet" : ""}
              </span>
            </li>
          ))}
        </ul>
      )}

      {impact.flags.length > 0 && (
        <ul aria-label="Points to weigh" className="flex flex-wrap gap-2">
          {impact.flags.map((flag) => (
            <li key={flag}>
              <Badge tone="warning">
                <TriangleAlert aria-hidden />
                {IMPACT_FLAG_TEXT[flag]}
              </Badge>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Stat({ label, value, detail, warn = false }: { label: string; value: string; detail: string; warn?: boolean }) {
  return (
    <div className="flex flex-col gap-0.5 rounded-tile bg-surface-1 px-3 py-2.5">
      <dt className="text-xs text-fg-muted">{label}</dt>
      <dd className="flex flex-col">
        <span className={cn("font-sans text-2xl font-semibold tabular-nums", warn ? "text-marigold" : "text-fg")}>{value}</span>
        <span className="text-xs text-fg-muted">{detail}</span>
      </dd>
    </div>
  );
}
