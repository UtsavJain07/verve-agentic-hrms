import Link from "next/link";

import { STAGE } from "@/lib/recruiting/stages";
import { isTestModel, rankScreenings, type ScreeningSummary } from "@/lib/recruiting/screening";

import { FlagBadges, TestModelChip } from "./flag-badges";
import { ScoreTiles } from "./score-tiles";

/** The link to one screening's scorecard. */
export function scorecardHref(screeningId: string): string {
  return `/app/recruiting/screenings/${encodeURIComponent(screeningId)}`;
}

/**
 * A job's screened applicants, best first as the API ranks them: the rank,
 * the applicant (a label such as "Candidate 07" in a blind job), where they
 * stand, the total as tiles, and the flags. Each row opens its scorecard.
 * Screenings that failed come last, without a rank.
 */
export function ScreeningList({ items }: { items: readonly ScreeningSummary[] }) {
  return (
    <ol aria-label="Screened applicants, best first" className="flex flex-col gap-2" data-testid="screening-list">
      {rankScreenings(items).map(({ rank, item, total }) => (
        <li
          key={item.id}
          className="relative flex flex-wrap items-center gap-x-4 gap-y-2 rounded-tile border border-grout bg-surface-1 px-4 py-3 transition-colors duration-hover hover:border-grout-strong"
          data-testid="screening-row"
          data-application-id={item.application_id}
          data-rank={rank ?? undefined}
        >
          <span className="w-8 font-mono text-sm text-fg-muted tabular-nums">{rank === null ? "–" : `#${rank}`}</span>
          <div className="flex min-w-0 flex-1 flex-col gap-0.5">
            {/* The name is the link; its hit area covers the whole row. */}
            <Link href={scorecardHref(item.id)} className="truncate text-base text-fg after:absolute after:inset-0 after:rounded-tile hover:underline" data-testid="screening-candidate">
              {item.candidate}
            </Link>
            <span className="text-sm text-fg-muted">{STAGE[item.stage].label}</span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <FlagBadges flags={item.flags} />
            {isTestModel(item.source) && <TestModelChip />}
          </div>
          {total === null ? <span className="text-md text-fg-muted">Not screened</span> : <ScoreTiles value={total} kind="total" />}
        </li>
      ))}
    </ol>
  );
}
