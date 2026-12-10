import Link from "next/link";
import { ArrowRight, Sparkles } from "lucide-react";

import { DepartmentChip } from "@/components/verve/department-chip";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { EmployeeCard } from "@/lib/api/types";
import { daysAgo } from "@/lib/people/dates";

/**
 * The people who joined in the last 30 days, newest first, as a row of
 * cards that scrolls sideways (and snaps) when it runs out of room.
 */
export function JoinersStrip({ joiners, asOf }: { joiners: EmployeeCard[]; asOf: string }) {
  return (
    <section aria-labelledby="joiners-heading" className="flex flex-col gap-4">
      <div className="flex items-baseline justify-between gap-3">
        <div className="flex flex-col gap-1">
          <h2 id="joiners-heading" className="text-xl text-fg">
            New joiners
          </h2>
          <p className="text-md text-fg-muted">Everyone who started in the last 30 days.</p>
        </div>
        <Link href="/app/people?sort=join_date" className="flex items-center gap-1 rounded-tile text-md text-fg-muted hover:text-fg">
          Everyone by start date
          <ArrowRight aria-hidden className="size-4" />
        </Link>
      </div>

      {joiners.length === 0 ? (
        <p className="flex items-center gap-3 rounded-card border border-dashed border-grout-strong px-5 py-6 text-md text-fg-muted">
          <Sparkles aria-hidden className="size-4 shrink-0" />
          No one joined in the last 30 days.
        </p>
      ) : (
        <ul className="-mx-1 flex snap-x snap-mandatory gap-grout overflow-x-auto px-1 pt-1 pb-3">
          {joiners.map((person, index) => (
            <li key={person.id} className="w-64 shrink-0 snap-start enter-tile" style={{ "--stagger": Math.min(index, 11) }}>
              <Link
                href={`/app/people/${person.id}`}
                className="glaze flex h-full flex-col gap-3 rounded-card p-4 transition-transform duration-ui ease-snappy hover:-translate-y-0.5 motion-reduce:transition-none motion-reduce:hover:translate-y-0"
              >
                <span className="flex items-center gap-3">
                  <TileAvatar name={person.name} color={person.tile_color} />
                  <span className="flex min-w-0 flex-col">
                    <span className="truncate text-base font-medium text-fg">{person.name}</span>
                    <span className="truncate text-sm text-fg-muted">{person.title}</span>
                  </span>
                </span>
                <span className="flex items-center justify-between gap-2 text-sm text-fg-muted">
                  <DepartmentChip name={person.department.name} hue={person.department.hue} />
                  <span className="shrink-0">Joined {daysAgo(person.join_date, asOf)}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
