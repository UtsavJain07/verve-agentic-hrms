import { CircleSlash, Quote, Star } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { matchText, quoteAnchorId, rejectionOf, type ScreeningCriterion } from "@/lib/recruiting/screening";

import { ScoreTiles } from "./score-tiles";

/**
 * One criterion of a scorecard: its score as tiles, weight and must-have,
 * the rationale, the quotes that count (each a link to its place in the
 * resume) and, muted, the quotes that do not with the reason. Without a
 * quote found in the resume it reads "No evidence" and scores 0, whatever
 * the model said.
 */
export function CriterionEvidence({ criterion }: { criterion: ScreeningCriterion }) {
  const headingId = `criterion-${criterion.criterion_id}`;
  const verified = criterion.evidence.filter((quote) => quote.verified);
  const rejected = criterion.evidence.filter((quote) => !quote.verified);
  return (
    <article aria-labelledby={headingId} className="flex flex-col gap-3 rounded-tile border border-grout bg-surface-1 p-4" data-testid="criterion" data-criterion={criterion.criterion_id}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1.5">
          <h3 id={headingId} className="text-lg text-fg">
            {criterion.name}
          </h3>
          <p className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
            <span className="tabular-nums">Weight {criterion.weight}</span>
            {criterion.must_have && (
              <Badge tone="brand">
                <Star aria-hidden />
                Must-have
              </Badge>
            )}
          </p>
        </div>
        <ScoreTiles value={criterion.score} kind="score" />
      </div>

      {criterion.no_evidence && (
        <p className="flex items-start gap-2 text-md text-fg-muted" data-testid="no-evidence">
          <CircleSlash aria-hidden className="mt-0.5 size-4 shrink-0" />
          <span>
            <span className="font-medium">No evidence</span>: no quote was found in the resume, so it scores 0
            {criterion.model_score > 0 ? ` (the model gave ${criterion.model_score})` : ""}.
          </span>
        </p>
      )}

      {criterion.rationale && <p className="text-md text-fg">{criterion.rationale}</p>}

      {verified.length > 0 && (
        <ul aria-label={`Evidence for ${criterion.name}`} className="flex flex-col gap-2">
          {verified.map((quote) => (
            <li key={quote.ordinal} className="flex flex-col gap-0.5">
              <a
                href={`#${quoteAnchorId(criterion.criterion_id, quote.ordinal)}`}
                className="group flex items-start gap-2 text-md text-fg underline-offset-4 hover:underline"
                data-testid="evidence-link"
              >
                <Quote aria-hidden className="mt-1 size-3.5 shrink-0 text-terracotta" />
                <span>{quote.quote}</span>
              </a>
              <span className="pl-5.5 text-xs text-fg-muted">{matchText(quote)}</span>
            </li>
          ))}
        </ul>
      )}

      {rejected.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <p className="text-sm text-fg-muted">Quotes that do not count</p>
          <ul className="flex flex-col gap-1.5" data-testid="rejected-quotes">
            {rejected.map((quote) => (
              <li key={quote.ordinal} className="text-sm text-fg-muted">
                <span>“{quote.quote}”</span> <span className="whitespace-nowrap">({rejectionOf(quote)})</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </article>
  );
}
