import Link from "next/link";
import { Network, Users } from "lucide-react";

import { Button } from "@/components/ui/button";
import { NumberTicker } from "@/components/verve/number-ticker";
import { Tile } from "@/components/verve/tile";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { Department } from "@/lib/api/types";
import { hueBackground } from "@/lib/people/department-hue";
import { cn } from "@/lib/utils";

interface DepartmentCardProps {
  department: Department;
  /** The department this one is part of, if any. */
  parent: Department | null;
  /** Everyone at the company, for the share. */
  total: number;
}

/**
 * One department: its headcount as the large figure (with the hires who have
 * not started yet beside it), its share of the company as a thin meter, and
 * who leads it. The colour tile beside the name is the department's colour
 * across Verve; the meter is one colour for all.
 */
export function DepartmentCard({ department, parent, total }: DepartmentCardProps) {
  const share = total === 0 ? 0 : department.headcount / total;
  const head = department.head && department.head.status !== "exited" ? department.head : null;
  const headingId = `department-${department.id}`;

  return (
    <Tile className="h-full">
      <div className="flex h-full flex-col gap-5">
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            <span aria-hidden className={cn("size-9 shrink-0 rotate-6 rounded-tile shadow-glaze", hueBackground(department.hue))} />
            <div className="flex min-w-0 flex-col">
              <h2 id={headingId} className="truncate text-xl text-fg">
                {department.name}
              </h2>
              {parent && <p className="truncate text-sm text-fg-muted">Part of {parent.name}</p>}
            </div>
          </div>
          <span className="rounded-chip border border-grout-strong px-2 py-0.5 font-mono text-xs text-fg-muted">{department.code}</span>
        </div>

        <div className="flex flex-col gap-2">
          <p className="flex items-baseline gap-2">
            <span className="font-sans text-4xl font-semibold tracking-tight text-fg tabular-nums">
              <NumberTicker value={department.headcount} />
            </span>
            <span className="text-md text-fg-muted">{department.headcount === 1 ? "person" : "people"}</span>
            {department.joining > 0 && <span className="text-sm text-fg-muted">+{department.joining} joining</span>}
          </p>
          <div className="flex items-center gap-3">
            <span aria-hidden className="h-1.5 flex-1 overflow-hidden rounded-chip bg-surface-3">
              <span className="grow-bar block h-full rounded-chip bg-terracotta" style={{ width: `${share * 100}%` }} />
            </span>
            <span className="text-sm text-fg-muted tabular-nums">{Math.round(share * 100)}% of the company</span>
          </div>
        </div>

        <div className="flex items-center gap-3 border-t border-grout pt-4">
          {head ? (
            <>
              <TileAvatar name={head.name} color={head.tile_color} size="md" />
              <div className="flex min-w-0 flex-col">
                <p className="text-sm text-fg-muted">Led by</p>
                <Link href={`/app/people/${head.id}`} className="truncate text-md text-fg underline-offset-4 hover:underline">
                  {head.name}
                </Link>
                <p className="truncate text-sm text-fg-muted">{head.title}</p>
              </div>
            </>
          ) : (
            <p className="text-md text-fg-muted">No head named yet.</p>
          )}
        </div>

        <div className="mt-auto flex flex-wrap gap-2">
          <Button asChild variant="secondary" size="sm">
            <Link href={`/app/people?department=${department.id}`} aria-describedby={headingId}>
              <Users aria-hidden />
              See the team
            </Link>
          </Button>
          {head && (
            <Button asChild variant="ghost" size="sm">
              <Link href={`/app/org?focus=${head.id}`} aria-describedby={headingId}>
                <Network aria-hidden />
                Org chart
              </Link>
            </Button>
          )}
        </div>
      </div>
    </Tile>
  );
}
