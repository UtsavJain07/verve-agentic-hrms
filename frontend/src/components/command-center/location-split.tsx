import { Tile } from "@/components/verve/tile";
import type { components } from "@/lib/api/schema";
import { cn } from "@/lib/utils";

type LocationHeadcount = components["schemas"]["LocationHeadcount"];

/*
 * Three location colours (--loc-1…3), checked as a set for colour-blind
 * separation in both themes. Colours follow the place, not its rank: each
 * location keeps its colour when the numbers change. Places past the third
 * share a neutral "other" tile, and every place is named in the legend.
 */
const SLOTS = [
  { fill: "bg-loc-1", ink: "text-(--loc-1-ink)" },
  { fill: "bg-loc-2", ink: "text-(--loc-2-ink)" },
  { fill: "bg-loc-3", ink: "text-(--loc-3-ink)" },
] as const;
const OTHER = { fill: "bg-fg-muted", ink: "text-bg" } as const;

/** A block narrower than this share prints no label (it would not fit); the legend still has it. */
const MIN_LABELLED_SHARE = 0.12;

/** Each location's colour, by the order of their names, so it never changes with the counts. */
function colourFor(rows: LocationHeadcount[]): Map<string, { fill: string; ink: string }> {
  const byName = [...rows].sort((a, b) => a.location.name.localeCompare(b.location.name));
  return new Map(byName.map((row, index) => [row.location.id, SLOTS[index] ?? OTHER]));
}

/**
 * Where people work, as one tall bar split into a block per location
 * (largest first) with each block's share printed on it, and a legend that
 * names every place with its headcount.
 */
export function LocationSplit({ rows }: { rows: LocationHeadcount[] }) {
  const total = rows.reduce((sum, row) => sum + row.headcount, 0);
  const colours = colourFor(rows);
  const visible = rows.filter((row) => row.headcount > 0);

  return (
    <Tile tilt={false} className="h-full">
      <div className="flex items-baseline justify-between gap-3">
        <h2 id="locations-heading" className="text-lg text-fg">
          Where people work
        </h2>
        <p className="text-sm text-fg-muted">{rows.length} locations</p>
      </div>
      {total === 0 ? (
        <p className="mt-6 text-md text-fg-muted">No one is assigned to a location yet.</p>
      ) : (
        <>
          <div aria-hidden className="mt-6 flex h-7 gap-0.5">
            {visible.map((row, index) => {
              const share = row.headcount / total;
              const colour = colours.get(row.location.id) ?? OTHER;
              return (
                <div
                  key={row.location.id}
                  className={cn("grow-bar flex items-center rounded-[4px] px-2 text-xs font-semibold", colour.fill, colour.ink)}
                  style={{ flexGrow: row.headcount, flexBasis: 0, "--stagger": index * 2 }}
                >
                  {share >= MIN_LABELLED_SHARE && `${Math.round(share * 100)}%`}
                </div>
              );
            })}
          </div>
          <ul aria-labelledby="locations-heading" className="mt-6 flex flex-col gap-2.5">
            {visible.map((row) => {
              const colour = colours.get(row.location.id) ?? OTHER;
              return (
                <li key={row.location.id} className="flex items-center gap-3 text-md">
                  <span aria-hidden className={cn("size-3 shrink-0 rounded-[3px]", colour.fill)} />
                  <span className="min-w-0 flex-1 truncate text-fg">
                    {row.location.name}
                    <span className="text-fg-muted"> · {row.location.city}</span>
                  </span>
                  <span className="text-fg tabular-nums">{row.headcount}</span>
                  <span className="w-10 text-right text-fg-muted tabular-nums">{Math.round((row.headcount / total) * 100)}%</span>
                </li>
              );
            })}
          </ul>
        </>
      )}
    </Tile>
  );
}
