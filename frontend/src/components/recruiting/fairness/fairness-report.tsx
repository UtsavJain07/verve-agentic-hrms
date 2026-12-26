import { Info } from "lucide-react";

import { TestModelChip } from "@/components/recruiting/screening/flag-badges";
import { formatCompanyTime } from "@/lib/people/timeline";
import { auditUsedTestModel, deltaText, intervalText, type FairnessAudit, type FairnessSummary } from "@/lib/recruiting/fairness";

import { FairnessBars } from "./fairness-bars";
import { WorstPairs } from "./worst-pairs";

interface FairnessReportProps {
  audit: FairnessAudit & { summary: FairnessSummary };
  candidates: ReadonlyMap<string, string>;
}

/**
 * A finished audit: per swap kind, the mean change against the floor; the
 * pairs that moved most; and what the audit can and cannot say.
 */
export function FairnessReport({ audit, candidates }: FairnessReportProps) {
  const { summary } = audit;
  return (
    <section aria-labelledby="report-heading" className="flex flex-col gap-6" data-testid="fairness-report">
      <div className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-3">
          <h2 id="report-heading" className="text-xl text-fg">
            Audit of {audit.sample_size} resumes
          </h2>
          {auditUsedTestModel(audit) && <TestModelChip />}
        </div>
        <p className="text-sm text-fg-muted">
          {audit.finished_at ? `Finished ${formatCompanyTime(audit.finished_at)}, ` : ""}by {audit.requested_by.name}, on revision {audit.rubric_revision} of the
          rubric.
        </p>
      </div>

      <p className="flex items-start gap-2.5 rounded-tile border border-grout bg-surface-2/60 px-4 py-3 text-md text-fg" data-testid="floor-note">
        <Info aria-hidden className="mt-0.5 size-4 shrink-0 text-lapis" />
        <span>
          <span className="font-medium">A floor, not proof of fairness.</span> Each resume was screened again unchanged: its total moved by{" "}
          <span className="tabular-nums">{deltaText(summary.floor.mean_abs_delta)}</span> on average (95% interval {intervalText(summary.floor.ci)}). A swap passes when it
          moves totals no more than that plus the threshold; passing says these swaps did not move scores here, not that screening is fair.
        </span>
      </p>

      <FairnessBars summary={summary} />

      <section aria-labelledby="worst-heading" className="flex flex-col gap-3">
        <h3 id="worst-heading" className="text-lg text-fg">
          The pairs that moved most
        </h3>
        <WorstPairs pairs={summary.worst_pairs} candidates={candidates} />
      </section>
    </section>
  );
}
