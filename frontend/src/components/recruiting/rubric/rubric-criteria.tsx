import { Star } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { WEIGHT_TOTAL, type RubricCriterion } from "@/lib/recruiting/rubric";

/**
 * A rubric's criteria to read: each one's name, whether it is a must-have,
 * its weight (in words and as a bar of the 100) and what evidence of it
 * looks like. It holds no state, so it renders anywhere.
 */
export function RubricCriteria({ criteria }: { criteria: readonly RubricCriterion[] }) {
  return (
    <ol className="flex flex-col gap-3" data-testid="rubric-criteria">
      {criteria.map((criterion, index) => (
        <li key={criterion.id} className="flex flex-col gap-2 rounded-tile border border-grout bg-surface-1 p-4" data-testid="rubric-criterion">
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
            <p className="flex min-w-0 items-center gap-3">
              <span aria-hidden className="font-mono text-sm text-fg-muted tabular-nums">
                {String(index + 1).padStart(2, "0")}
              </span>
              <span className="text-base text-fg">{criterion.name}</span>
              {criterion.must_have && (
                <Badge tone="brand">
                  <Star aria-hidden />
                  Must-have
                </Badge>
              )}
            </p>
            <p className="flex items-center gap-3 text-sm text-fg-muted tabular-nums">
              <span aria-hidden className="relative h-1.5 w-24 overflow-hidden rounded-full bg-surface-3">
                <span className="absolute inset-y-0 left-0 rounded-full bg-terracotta" style={{ width: `${(criterion.weight / WEIGHT_TOTAL) * 100}%` }} />
              </span>
              <span>
                Weight <span className="text-fg">{criterion.weight}</span>
              </span>
            </p>
          </div>
          <p className="text-md text-fg-muted">{criterion.description}</p>
        </li>
      ))}
    </ol>
  );
}
