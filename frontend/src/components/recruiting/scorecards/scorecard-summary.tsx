import { EyeOff, Hourglass } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { TileAvatar } from "@/components/verve/tile-avatar";
import { kindLabel } from "@/lib/recruiting/interviews";
import {
  COMPETENCIES,
  awaitingText,
  formatMean,
  meanShare,
  recommendationLabel,
  recommendationSummary,
  recommendationTone,
  type AggregateView,
  type ScorecardSummaryView,
  type ScorecardView,
} from "@/lib/recruiting/scorecards";

/**
 * What the panel made of an application. While the viewer still has a
 * scorecard to write, only their own shows (if any), with a note that the
 * rest follow once theirs is in; then the means per competency as bars,
 * how the recommendations fell, and every scorecard with its notes.
 */
export function ScorecardSummary({ summary }: { summary: ScorecardSummaryView }) {
  const waiting = awaitingText(summary.awaiting);
  return (
    <div className="flex flex-col gap-5" data-testid="scorecard-summary">
      {summary.hiddenUntilSubmitted && (
        <p className="flex items-start gap-2.5 rounded-tile border border-grout bg-surface-1 px-3 py-2.5 text-md text-fg" data-testid="scorecards-hidden">
          <EyeOff aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-muted" />
          Submit yours to see the panel&apos;s scorecards. Until then nobody&apos;s ratings can sway yours.
        </p>
      )}
      {summary.aggregate && <Aggregate aggregate={summary.aggregate} />}
      {summary.scorecards.length > 0 && (
        <ul aria-label="Scorecards" className="flex flex-col gap-3">
          {summary.scorecards.map((scorecard) => (
            <ScorecardItem key={scorecard.id} scorecard={scorecard} />
          ))}
        </ul>
      )}
      {!summary.hiddenUntilSubmitted && summary.scorecards.length === 0 && <p className="text-md text-fg-muted">No scorecards yet.</p>}
      {waiting && (
        <p className="flex items-center gap-2 text-sm text-fg-muted">
          <Hourglass aria-hidden className="size-3.5" />
          {waiting}
        </p>
      )}
    </div>
  );
}

/** The panel's means, one bar per competency on the 4-point scale, and the recommendations. */
function Aggregate({ aggregate }: { aggregate: AggregateView }) {
  if (aggregate.count === 0) {
    return null;
  }
  return (
    <section
      aria-label="The panel's ratings"
      className="flex flex-col gap-3 rounded-tile border border-grout bg-surface-2/60 p-4"
      data-testid="scorecard-aggregate"
    >
      <p className="text-sm text-fg-muted">
        Means of {aggregate.count} {aggregate.count === 1 ? "scorecard" : "scorecards"}, out of 4
      </p>
      <ul className="flex flex-col gap-2">
        {COMPETENCIES.map(({ key, label }) => (
          <li key={key} className="grid grid-cols-[8.5rem_minmax(0,1fr)_2.5rem] items-center gap-3 text-sm">
            <span className="text-fg">{label}</span>
            <span aria-hidden className="h-2 overflow-hidden rounded-chip bg-surface-3">
              <span className="grow-bar block h-full rounded-chip bg-terracotta" style={{ width: `${meanShare(aggregate.means[key])}%` }} />
            </span>
            <span className="text-right text-fg tabular-nums">{formatMean(aggregate.means[key])}</span>
          </li>
        ))}
      </ul>
      <p className="text-md text-fg" data-testid="recommendation-summary">
        {recommendationSummary(aggregate.recommendations)}
      </p>
    </section>
  );
}

function ScorecardItem({ scorecard }: { scorecard: ScorecardView }) {
  const { interviewer } = scorecard;
  return (
    <li className="flex flex-col gap-2.5 rounded-tile border border-grout bg-surface-1 p-4" data-testid="scorecard">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <TileAvatar name={interviewer.name} color={interviewer.tileColor} size="sm" />
        <span className="flex min-w-0 flex-col">
          <span className="text-md font-medium text-fg">{interviewer.name}</span>
          <span className="text-sm text-fg-muted">{kindLabel(scorecard.interviewKind)}</span>
        </span>
        <Badge tone={recommendationTone(scorecard.recommendation)}>{recommendationLabel(scorecard.recommendation)}</Badge>
      </div>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-3">
        {COMPETENCIES.map(({ key, label }) => (
          <div key={key} className="flex justify-between gap-2">
            <dt className="text-fg-muted">{label}</dt>
            <dd className="text-fg tabular-nums">{scorecard.ratings[key]}</dd>
          </div>
        ))}
      </dl>
      <p className="text-md break-words whitespace-pre-line text-fg">{scorecard.notes}</p>
    </li>
  );
}
