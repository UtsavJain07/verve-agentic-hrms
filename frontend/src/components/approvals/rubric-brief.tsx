import { ListChecks, Sparkles, Star } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { RubricSubjectView } from "@/lib/approvals/subjects";

/**
 * What a screening rubric is about: the job, the revision, each criterion
 * with its weight and whether it is a must-have, whether AI drafted it, and
 * what approving does. The HR person who wrote it is on the card around it;
 * nobody approves their own.
 */
export function RubricBrief({ subject }: { subject: RubricSubjectView }) {
  return (
    <section aria-labelledby="rubric-brief-heading" className="flex flex-col gap-3 rounded-tile border border-grout bg-surface-2/60 p-4" data-testid="rubric-brief">
      <div className="flex flex-wrap items-center gap-2.5">
        <h3 id="rubric-brief-heading" className="text-base font-medium text-fg">
          Screening rubric
        </h3>
        {subject.draftedByAi && (
          <Badge tone="ai">
            <Sparkles aria-hidden />
            Drafted with AI
          </Badge>
        )}
      </div>
      <dl className="grid gap-x-6 gap-y-2.5 sm:grid-cols-2">
        <div className="flex min-w-0 flex-col gap-0.5">
          <dt className="text-sm text-fg-muted">Job</dt>
          <dd className="text-md break-words text-fg">{subject.jobTitle}</dd>
        </div>
        <div className="flex min-w-0 flex-col gap-0.5">
          <dt className="text-sm text-fg-muted">Revision</dt>
          <dd className="text-md text-fg tabular-nums">{subject.revision}</dd>
        </div>
      </dl>
      <ol aria-label="Criteria" className="flex flex-col divide-y divide-grout rounded-tile border border-grout bg-surface-1">
        {subject.criteria.map((criterion) => (
          <li key={criterion.name} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 px-3 py-2">
            <span className="flex min-w-0 items-center gap-2 text-md text-fg">
              {criterion.name}
              {criterion.mustHave && (
                <Badge tone="brand">
                  <Star aria-hidden />
                  Must-have
                </Badge>
              )}
            </span>
            <span className="text-sm text-fg-muted tabular-nums">Weight {criterion.weight}</span>
          </li>
        ))}
      </ol>
      <p className="flex items-start gap-2 text-sm text-fg-muted">
        <ListChecks aria-hidden className="mt-0.5 size-3.5 shrink-0" />
        Approving makes this the rubric the job&apos;s AI screening scores against; an earlier approved revision is superseded. Rejecting returns it to HR, with your note.
      </p>
    </section>
  );
}
