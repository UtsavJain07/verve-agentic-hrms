import { Tile, type TileAccent } from "@/components/verve/tile";
import { NumberTicker } from "@/components/verve/number-ticker";
import type { DashboardSummary } from "@/lib/api/types";
import { joiningNote } from "@/lib/org/joining";
import { cn } from "@/lib/utils";

interface Kpi {
  label: string;
  value: number;
  note: string;
  accent?: TileAccent;
}

function percentOf(part: number, whole: number): string {
  return whole === 0 ? "0%" : `${Math.round((part / whole) * 100)}%`;
}

/**
 * The four headline counts. Headcount leads as the page's one large figure;
 * the others are smaller stat tiles. Every count rolls up to its value on
 * arrival (once, CSS only). Hires who have not started yet are not in the
 * headcount; its note names them and their first start date.
 */
export function KpiRow({ summary }: { summary: DashboardSummary }) {
  const onNotice = Math.max(0, summary.headcount - summary.active);
  const joining = joiningNote(summary.joining);
  const kpis: Kpi[] = [
    {
      label: "Headcount",
      value: summary.headcount,
      note: joining ? `Employed today; ${joining}` : "People employed today",
      accent: "terracotta",
    },
    { label: "Active", value: summary.active, note: `${percentOf(summary.active, summary.headcount)} of headcount` },
    { label: "Serving notice", value: onNotice, note: "Leaving on a set date" },
    {
      label: "Joined in 30 days",
      value: summary.joiners_last_30_days.length,
      note: "Newest faces below",
      accent: "jade",
    },
  ];

  return (
    <ul className="grid gap-grout sm:grid-cols-2 lg:grid-cols-4" aria-label="Headline numbers">
      {kpis.map(({ label, value, note, accent }, index) => (
        <li key={label} className="enter-tile" style={{ "--stagger": index }}>
          <Tile accent={accent} className="h-full">
            <p className="text-md text-fg-muted">{label}</p>
            <p
              className={cn(
                "mt-2 font-sans font-semibold tracking-tight text-fg",
                index === 0 ? "text-4xl" : "text-3xl",
              )}
            >
              <NumberTicker value={value} />
            </p>
            <p className="mt-1 text-sm text-fg-muted">{note}</p>
          </Tile>
        </li>
      ))}
    </ul>
  );
}
