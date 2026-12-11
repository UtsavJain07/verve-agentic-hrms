import { CalendarCheck } from "lucide-react";

import { Tile } from "@/components/verve/tile";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { Absence } from "@/lib/api/types";
import type { Settled } from "@/lib/api/request";

import { TileFooterLink } from "./tile-footer-link";

/** Faces shown before "and N more". */
const SHOWN = 6;

/** What else to say about someone's day off, beyond their name. */
function noteOf(absence: Absence): string | null {
  const parts = [];
  if (absence.half_day_start || absence.half_day_end) {
    parts.push("part of the day");
  }
  if (absence.status === "pending") {
    parts.push("not approved yet");
  }
  return parts.length > 0 ? parts.join(", ") : null;
}

/** Who is out today, from availability only: never the kind of leave or the reason. */
export function WhosOut({ result }: { result: Settled<Absence[]> }) {
  return (
    <Tile tilt={false} className="h-full min-h-56" data-testid="whos-out">
      <div className="flex h-full flex-col gap-4">
        <div className="flex items-baseline justify-between gap-3">
          <h3 className="text-lg text-fg">Who’s out today</h3>
          {result.ok && <span className="text-sm text-fg-muted tabular-nums">{result.data.length} out</span>}
        </div>
        {!result.ok ? (
          <p className="text-md text-fg-muted">This could not be loaded just now.</p>
        ) : result.data.length === 0 ? (
          <p className="flex items-center gap-2 text-md text-fg-muted">
            <CalendarCheck aria-hidden className="size-4" />
            Everyone is in today.
          </p>
        ) : (
          <ul className="flex flex-col gap-2">
            {result.data.slice(0, SHOWN).map((absence) => {
              const note = noteOf(absence);
              return (
                <li key={`${absence.employee.id}-${absence.starts_on}`} className="flex items-center gap-2.5 text-md">
                  <TileAvatar name={absence.employee.name} color={absence.employee.tile_color} size="xs" />
                  <span className="truncate text-fg">{absence.employee.name}</span>
                  {note && <span className="truncate text-sm text-fg-muted">{note}</span>}
                </li>
              );
            })}
            {result.data.length > SHOWN && <li className="text-sm text-fg-muted">and {result.data.length - SHOWN} more</li>}
          </ul>
        )}
        <TileFooterLink href="/app/leave/calendar">Team calendar</TileFooterLink>
      </div>
    </Tile>
  );
}
